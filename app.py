#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wool Portal — 轻量化自托管个人服务与自动化羊毛中控台（零第三方依赖）。"""
import concurrent.futures
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HOST = os.environ.get("PORTAL_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORTAL_PORT", "8888"))
BASE_DIR = Path(__file__).parent
DATA_DIR = Path(os.environ.get("PORTAL_DATA_DIR", str(BASE_DIR)))
DATA_FILE = DATA_DIR / "services.json"
EXAMPLE_FILE = BASE_DIR / "services.example.json"
VISITS_FILE = DATA_DIR / "visits.json"
STATIC_DIR = BASE_DIR / "static"

TUNNEL_HOST = os.environ.get("PORTAL_TUNNEL_HOST", "").strip()
TUNNEL_PORT = int(os.environ.get("PORTAL_TUNNEL_PORT", "0") or "0")
TUNNEL_LABEL = os.environ.get("PORTAL_TUNNEL_LABEL", "出口隧道").strip() or "出口隧道"

CAIYUN_ENV = Path(os.environ.get("PORTAL_CAIYUN_ENV", "").strip()) if os.environ.get("PORTAL_CAIYUN_ENV", "").strip() else None
CAIYUN_MYSQL_CONTAINER = os.environ.get("PORTAL_CAIYUN_MYSQL_CONTAINER", "caiyun-mysql").strip()

_CACHE = {"ts": 0.0, "data": None}
_VISITS_LOCK = threading.Lock()
CACHE_TTL = 15.0


def ensure_data_file() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not DATA_FILE.exists() and EXAMPLE_FILE.exists():
        shutil.copyfile(EXAMPLE_FILE, DATA_FILE)


def load_config() -> dict:
    ensure_data_file()
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, DATA_FILE)
    _CACHE["ts"] = 0.0


def load_visits() -> dict:
    if not VISITS_FILE.exists():
        return {}
    try:
        data = json.loads(VISITS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def bump_visit(item_id: str) -> dict:
    with _VISITS_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        visits = load_visits()
        if item_id:
            visits[item_id] = int(visits.get(item_id, 0)) + 1
            tmp = VISITS_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(visits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, VISITS_FILE)
        return visits


def check_tunnel() -> dict:
    if not TUNNEL_HOST or TUNNEL_PORT <= 0:
        return {"enabled": False}
    t0 = time.monotonic()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.2)
    try:
        s.connect((TUNNEL_HOST, TUNNEL_PORT))
        ms = int((time.monotonic() - t0) * 1000)
        return {"enabled": True, "ok": True, "ms": ms, "label": f"{TUNNEL_LABEL}正常"}
    except Exception:
        return {"enabled": True, "ok": False, "ms": 0, "label": f"{TUNNEL_LABEL}离线"}
    finally:
        try:
            s.close()
        except Exception:
            pass


def _mask_phone(phone: str) -> str:
    s = (phone or "").strip()
    if len(s) >= 7:
        return f"{s[:3]}****{s[-4:]}"
    return s


def read_caiyun_stats() -> dict:
    disabled = {
        "enabled": False, "ok": False, "accounts": 0, "total_accounts": 0,
        "warning_accounts": 0, "clouds": 0, "today_diff": 0, "list": [],
    }
    if CAIYUN_ENV is None or not CAIYUN_ENV.exists():
        return disabled
    failed = dict(disabled, enabled=True)
    mysql_pw = ""
    for line in CAIYUN_ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("MYSQL_ROOT_PASSWORD="):
            mysql_pw = line.split("=", 1)[1].strip()
            break
    if not mysql_pw:
        return failed
    try:
        env = dict(os.environ, MYSQL_PWD=mysql_pw)
        sql = (
            "SELECT a.id, COALESCE(NULLIF(TRIM(a.remark),''), ''), COALESCE(a.phone,''), "
            "COALESCE(a.cloud_count,0), COALESCE(a.is_active,0), COALESCE(a.jwt_error_count,0), "
            "COALESCE(a.expire_at,0), COALESCE(cs.cloud_diff,0) "
            "FROM accounts a "
            "LEFT JOIN cloud_stats cs ON cs.account_id = a.id AND cs.date = CURDATE() AND cs.deleted_at IS NULL "
            "WHERE a.deleted_at IS NULL "
            "ORDER BY a.is_active DESC, a.cloud_count DESC, a.id ASC;"
        )
        out = subprocess.check_output(
            [
                "docker", "exec", "-e", f"MYSQL_PWD={mysql_pw}", CAIYUN_MYSQL_CONTAINER,
                "mysql", "--default-character-set=utf8mb4", "-uroot", "-D", "caiyun", "-N", "-B", "-e", sql,
            ],
            stderr=subprocess.DEVNULL,
            timeout=4,
            env=env,
        ).decode("utf-8", errors="replace").strip()
        now_sec = time.time()
        acct_list = []
        active_cnt = 0
        warn_cnt = 0
        total_clouds = 0
        total_diff = 0
        for line in out.splitlines():
            if not line.strip():
                continue
            cols = line.split("\t")
            if len(cols) < 8:
                continue
            aid = int(cols[0])
            remark = cols[1].strip()
            phone_masked = _mask_phone(cols[2])
            clouds = int(cols[3] or 0)
            is_active = int(cols[4] or 0) == 1
            jwt_err = int(cols[5] or 0)
            exp_raw = int(cols[6] or 0)
            today_diff = int(cols[7] or 0)

            days_left = None
            if exp_raw > 0:
                exp_sec = exp_raw / 1000.0 if exp_raw > 10**11 else float(exp_raw)
                days_left = int((exp_sec - now_sec) // 86400)

            if not is_active:
                health = "off"
                status_label = "已停用"
            elif days_left is not None and days_left < 0:
                health = "off"
                status_label = "已过期"
            elif jwt_err > 0:
                health = "warn"
                status_label = f"Token异常({jwt_err})"
            elif days_left is not None and days_left <= 3:
                health = "warn"
                status_label = f"剩{days_left}天"
            elif days_left is not None:
                health = "ok"
                status_label = f"剩{days_left}天"
            else:
                health = "ok"
                status_label = "正常"

            if is_active:
                active_cnt += 1
                total_clouds += clouds
                total_diff += today_diff
            if health != "ok":
                warn_cnt += 1

            acct_list.append({
                "id": aid,
                "remark": remark,
                "phone_masked": phone_masked,
                "clouds": clouds,
                "today_diff": today_diff,
                "is_active": is_active,
                "jwt_error_count": jwt_err,
                "days_left": days_left,
                "health": health,
                "status_label": status_label,
            })

        return {
            "enabled": True,
            "ok": True,
            "accounts": active_cnt,
            "total_accounts": len(acct_list),
            "warning_accounts": warn_cnt,
            "clouds": total_clouds,
            "today_diff": total_diff,
            "list": acct_list,
        }
    except Exception:
        pass
    return failed


def probe_one(item: dict) -> tuple[str, dict]:
    iid = item.get("id", "")
    target = (item.get("probe_url") or "").strip()
    if not target:
        return iid, {"state": "lan", "ms": None}
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(target, method="GET", headers={"User-Agent": "WoolPortal/1.0"})
        with urllib.request.urlopen(req, timeout=2.2) as r:
            ms = int((time.monotonic() - t0) * 1000)
            return iid, {"state": "up", "code": r.status, "ms": ms}
    except urllib.error.HTTPError as e:
        ms = int((time.monotonic() - t0) * 1000)
        if 200 <= e.code < 500:
            return iid, {"state": "up", "code": e.code, "ms": ms}
        return iid, {"state": "down", "code": e.code, "ms": ms}
    except Exception:
        try:
            u = urlparse(target)
            host = u.hostname
            port = u.port or (443 if u.scheme == "https" else 80)
            s = socket.create_connection((host, port), timeout=1.5)
            s.close()
            ms = int((time.monotonic() - t0) * 1000)
            return iid, {"state": "up", "code": 0, "ms": ms}
        except Exception:
            return iid, {"state": "down", "ms": None}


def collect_status(force: bool = False) -> dict:
    now = time.monotonic()
    if not force and _CACHE["data"] is not None and (now - _CACHE["ts"]) < CACHE_TTL:
        data = dict(_CACHE["data"])
        data["visits"] = load_visits()
        return data

    cfg = load_config()
    items = [it for g in cfg.get("groups", []) for it in g.get("items", [])]
    statuses = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        fut_tunnel = ex.submit(check_tunnel)
        fut_caiyun = ex.submit(read_caiyun_stats)
        futs = [ex.submit(probe_one, it) for it in items]
        for f in futs:
            k, v = f.result()
            statuses[k] = v
        tunnel = fut_tunnel.result()
        caiyun = fut_caiyun.result()

    probed = [v for v in statuses.values() if v["state"] in ("up", "down")]
    up_cnt = sum(1 for v in probed if v["state"] == "up")
    data = {
        "ts": int(time.time()),
        "tunnel": tunnel,
        "caiyun": caiyun,
        "summary": {"up": up_cnt, "total": len(probed)},
        "items": statuses,
        "visits": load_visits(),
    }
    _CACHE["ts"] = now
    _CACHE["data"] = data
    return data


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send_json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, ctype: str):
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        if p == "/api/health":
            self._send_json(200, {"ok": True})
        elif p == "/api/config":
            self._send_json(200, load_config())
        elif p == "/api/status":
            force = "force=1" in (u.query or "")
            self._send_json(200, collect_status(force=force))
        elif p in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        elif p == "/icon.svg":
            self._send_file(STATIC_DIR / "icon.svg", "image/svg+xml; charset=utf-8")
        else:
            self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > 256 * 1024:
            self._send_json(400, {"ok": False, "error": "请求体大小异常"})
            return
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            body = json.loads(raw)
        except Exception:
            self._send_json(400, {"ok": False, "error": "JSON 格式错误"})
            return

        if u.path == "/api/config":
            if not isinstance(body, dict) or not isinstance(body.get("groups"), list):
                self._send_json(400, {"ok": False, "error": "配置格式无效"})
                return
            save_config(body)
            self._send_json(200, {"ok": True})
        elif u.path == "/api/visit":
            iid = str(body.get("id", "")).strip()
            visits = bump_visit(iid)
            self._send_json(200, {"ok": True, "visits": visits})
        else:
            self.send_error(404)


if __name__ == "__main__":
    ensure_data_file()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.serve_forever()
