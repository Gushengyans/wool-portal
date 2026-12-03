#!/usr/bin/env python3
"""
Zero-dependency Antigravity 2.0 MCP Server + Visual Cockpit for Wool Portal.
Connects to a self-hosted Wool Portal instance with optional persistent SSH
ControlMaster jump tunnel acceleration and automatic direct fallback.
Compatible with macOS system /usr/bin/python3 (Python 3.9+).
"""

from __future__ import annotations

import atexit
import concurrent.futures
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

SERVER_NAME = "wool-portal"
SERVER_VERSION = "1.1.0"
PROTOCOL_VERSION = "2024-11-05"

APP_URI = "ui://wool-portal/panel.html"
APP_MIME = "text/html;profile=mcp-app"
PLUGIN_DIR = Path(__file__).resolve().parent
PANEL_HTML_PATH = PLUGIN_DIR / "panel.html"
HOME = str(Path.home())

PORTAL_BASE = os.environ.get("WOOL_PORTAL_URL", "http://127.0.0.1:8888").rstrip("/")
_PARSED_PORTAL = urlparse(PORTAL_BASE)
PORTAL_TARGET_HOST = _PARSED_PORTAL.hostname or "127.0.0.1"
PORTAL_TARGET_PORT = _PARSED_PORTAL.port or (443 if _PARSED_PORTAL.scheme == "https" else 80)

JUMP_ENABLED = os.environ.get("WOOL_JUMP_ENABLED", "0") == "1"
JUMP_HOST = os.environ.get("WOOL_JUMP_HOST", "").strip()
JUMP_USER = os.environ.get("WOOL_JUMP_USER", "ubuntu")
JUMP_KEY = os.path.expanduser(os.environ.get("WOOL_JUMP_KEY", "").strip())

MUX_DIR = Path(f"/tmp/wool-portal-mux-{os.getuid()}")
TUNNEL_SOCK = MUX_DIR / f"jump-{os.getpid()}.sock"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_SEND_LOCK = threading.Lock()
_TUNNEL_LOCK = threading.Lock()
_TUNNEL_STATE: dict = {"port": None, "last_ok": 0.0}


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _port_listening(port: int | None, timeout: float = 0.4) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _check_mux_alive() -> bool:
    if not TUNNEL_SOCK.exists():
        return False
    try:
        r = subprocess.run(
            ["ssh", "-n", "-S", str(TUNNEL_SOCK), "-O", "check", f"{JUMP_USER}@{JUMP_HOST}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            close_fds=True,
        )
        return r.returncode == 0
    except Exception:
        return False


def _close_tunnel() -> None:
    if TUNNEL_SOCK.exists():
        try:
            subprocess.run(
                ["ssh", "-n", "-S", str(TUNNEL_SOCK), "-O", "exit", f"{JUMP_USER}@{JUMP_HOST}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                close_fds=True,
            )
        except Exception:
            pass
    try:
        if TUNNEL_SOCK.exists():
            TUNNEL_SOCK.unlink()
    except Exception:
        pass
    _TUNNEL_STATE["port"] = None
    _TUNNEL_STATE["last_ok"] = 0.0


atexit.register(_close_tunnel)


def ensure_tunnel(force_reset: bool = False) -> int | None:
    if not JUMP_ENABLED or not JUMP_HOST or not JUMP_KEY or not Path(JUMP_KEY).is_file():
        return None
    with _TUNNEL_LOCK:
        cur_port = _TUNNEL_STATE.get("port")
        now = time.monotonic()
        if not force_reset and cur_port:
            if now - _TUNNEL_STATE.get("last_ok", 0.0) < 15.0 and _port_listening(cur_port, 0.35):
                return cur_port
            if _check_mux_alive() and _port_listening(cur_port, 0.5):
                _TUNNEL_STATE["last_ok"] = now
                return cur_port

        _close_tunnel()
        try:
            MUX_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(MUX_DIR, 0o700)
            local_port = _pick_free_port()
            r = subprocess.run(
                [
                    "ssh",
                    "-n",
                    "-f",
                    "-N",
                    "-M",
                    "-S",
                    str(TUNNEL_SOCK),
                    "-i",
                    JUMP_KEY,
                    "-L",
                    f"127.0.0.1:{local_port}:{PORTAL_TARGET_HOST}:{PORTAL_TARGET_PORT}",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "RequestTTY=no",
                    "-o",
                    "IdentitiesOnly=yes",
                    "-o",
                    "StrictHostKeyChecking=accept-new",
                    "-o",
                    "ConnectTimeout=6",
                    "-o",
                    "ExitOnForwardFailure=yes",
                    "-o",
                    "ServerAliveInterval=20",
                    "-o",
                    "ServerAliveCountMax=3",
                    "-o",
                    "PubkeyAcceptedAlgorithms=+ssh-rsa",
                    f"{JUMP_USER}@{JUMP_HOST}",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=10,
                close_fds=True,
            )
            if r.returncode != 0:
                err_msg = (r.stderr or b"").decode("utf-8", errors="ignore").strip()
                sys.stderr.write(f"[wool-portal] ssh jump tunnel failed: {err_msg}\n")
                sys.stderr.flush()
                _close_tunnel()
                return None

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if _port_listening(local_port, 0.25):
                    _TUNNEL_STATE["port"] = local_port
                    _TUNNEL_STATE["last_ok"] = time.monotonic()
                    return local_port
                time.sleep(0.08)

            _close_tunnel()
            return None
        except Exception as exc:
            sys.stderr.write(f"[wool-portal] ssh jump tunnel exception: {exc}\n")
            sys.stderr.flush()
            _close_tunnel()
            return None


def _raw_http_json(base_url: str, method: str, path: str, payload: dict | None, timeout: float) -> dict:
    url = f"{base_url}{path}"
    data = None
    headers = {"Accept": "application/json", "User-Agent": "WoolPortalMCP/1.1"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def _http_json(method: str, path: str, payload: dict | None = None, timeout: float = 10.0) -> tuple[dict, str]:
    # 1) Prefer persistent SSH tunnel via Chuncheon ARM
    port = ensure_tunnel(force_reset=False)
    if port:
        try:
            data = _raw_http_json(f"http://127.0.0.1:{port}", method, path, payload, timeout=timeout)
            _TUNNEL_STATE["last_ok"] = time.monotonic()
            return data, "SSH 跳板"
        except Exception as first_exc:
            # Tunnel may have gone stale (e.g. after Mac sleep); reset once and retry
            sys.stderr.write(f"[wool-portal] tunnel request failed ({first_exc}), resetting tunnel...\n")
            sys.stderr.flush()
            port2 = ensure_tunnel(force_reset=True)
            if port2:
                try:
                    data = _raw_http_json(f"http://127.0.0.1:{port2}", method, path, payload, timeout=timeout)
                    _TUNNEL_STATE["last_ok"] = time.monotonic()
                    return data, "SSH 跳板"
                except Exception:
                    pass

    # 2) Fallback to direct Tailscale access to Tokyo ARM
    data = _raw_http_json(PORTAL_BASE, method, path, payload, timeout=timeout)
    return data, "直连"


def fetch_snapshot(force: bool = False) -> dict:
    try:
        # Warm tunnel once before parallel GETs so both requests reuse the same live mux
        ensure_tunnel(force_reset=False)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f_cfg = ex.submit(_http_json, "GET", "/api/config", None, 10.0)
            f_st = ex.submit(_http_json, "GET", "/api/status?force=1" if force else "/api/status", None, 14.0)
            cfg, route = f_cfg.result()
            notice = ""
            try:
                st, st_route = f_st.result()
                route = st_route or route
            except Exception as st_exc:
                st = {}
                notice = f"状态探活偏慢，已先加载服务卡片（{st_exc}）"
        res = {
            "ok": True,
            "portal_url": PORTAL_BASE,
            "route": route,
            "config": cfg,
            "status": st,
            "fetched_at": time.strftime("%H:%M:%S"),
        }
        if notice:
            res["notice"] = notice
        return res
    except Exception as exc:
        return {
            "ok": False,
            "portal_url": PORTAL_BASE,
            "error": f"连接羊毛中控台 ({PORTAL_BASE}) 失败：{exc}",
            "fetched_at": time.strftime("%H:%M:%S"),
        }


def format_status_text(snap: dict) -> str:
    if not snap.get("ok"):
        return snap.get("error") or "无法连接到羊毛中控台"
    cfg = snap.get("config") or {}
    st = snap.get("status") or {}
    tunnel = st.get("tunnel") or {}
    caiyun = st.get("caiyun") or {}
    summary = st.get("summary") or {}
    items_status = st.get("items") or {}
    route = snap.get("route") or ""
    route_suffix = f" | {route}" if route else ""

    lines = [
        f"羊毛中控台实时状态（{snap.get('fetched_at', '')}{route_suffix} | {snap.get('portal_url')}）",
        f"- 出口隧道：{tunnel.get('label', '未知')}",
    ]
    if caiyun.get("ok"):
        warn_cnt = int(caiyun.get("warning_accounts") or 0)
        today_diff = int(caiyun.get("today_diff") or 0)
        extra = []
        if today_diff > 0:
            extra.append(f"今日 +{today_diff:,}")
        if warn_cnt > 0:
            extra.append(f"{warn_cnt} 个异常")
        extra_txt = f"（{'，'.join(extra)}）" if extra else ""
        lines.append(f"- 移动云盘：{caiyun.get('accounts', 0)} 个活跃账号，共 {caiyun.get('clouds', 0):,} 云朵{extra_txt}")
        for a in caiyun.get("list") or []:
            label = a.get("remark") or a.get("phone_masked") or f"账号#{a.get('id')}"
            phone_part = f" ({a.get('phone_masked')})" if a.get("remark") and a.get("phone_masked") else ""
            diff_part = f" 今日+{int(a.get('today_diff') or 0):,}" if int(a.get("today_diff") or 0) > 0 else ""
            lines.append(f"    * {label}{phone_part}: {int(a.get('clouds') or 0):,} 云朵{diff_part} [{a.get('status_label', '正常')}]")
    lines.append(f"- 云端服务在线：{summary.get('up', 0)}/{summary.get('total', 0)}")
    lines.append("")

    for g in cfg.get("groups") or []:
        lines.append(f"【{g.get('name', '')}】")
        for it in g.get("items") or []:
            ist = items_status.get(it.get("id", "")) or {}
            state = ist.get("state", "unknown")
            if state == "up":
                st_txt = f"在线 {ist.get('ms', '-')}ms"
            elif state == "down":
                st_txt = "离线"
            elif state == "lan":
                st_txt = "内网直达"
            else:
                st_txt = "未知"
            lines.append(f"  - {it.get('name')} [{st_txt}] -> {it.get('url')}")
    return "\n".join(lines)


def open_external_url(url: str) -> tuple[bool, str]:
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        return False, "仅支持打开 http/https 链接"
    try:
        subprocess.Popen(["/usr/bin/open", url.strip()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, f"已在浏览器打开 {url.strip()}"
    except Exception as exc:
        return False, f"打开浏览器失败：{exc}"


TOOLS = [
    {
        "name": "wool_panel",
        "title": "羊毛中控台",
        "description": "打开个人羊毛中控台可视化面板，查看出口隧道状态、移动云盘多账号实时云朵明细与自托管服务入口，支持一键跳转和增删改管理。",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {
            "ui": {"resourceUri": APP_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "羊毛中控台"},
                    {"type": "global", "title": "羊毛中控台"},
                ]
            },
        },
    },
    {
        "name": "wool_status",
        "description": "实时查询出口隧道、移动云盘当前云朵数以及羊毛中控台内全部服务的在线状态与访问地址。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "description": "是否强制跳过缓存重新探活", "default": True},
            },
        },
    },
    {
        "name": "wool_panel_action",
        "description": "App-only backend endpoint for the Wool Portal UI panel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["refresh", "visit", "save_config", "open_url"],
                },
                "force": {"type": "boolean"},
                "id": {"type": "string"},
                "url": {"type": "string"},
                "config": {"type": "object"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]

RESOURCES = [
    {
        "uri": APP_URI,
        "name": "羊毛中控台面板",
        "description": "Live visual portal for personal automation and self-hosted services",
        "mimeType": APP_MIME,
        "_meta": {"ui": {"prefersBorder": False}},
    }
]


def handle_tool_call(name: str, args: dict) -> dict:
    try:
        if name == "wool_panel":
            snap = fetch_snapshot(force=False)
            if snap.get("ok"):
                st = snap.get("status") or {}
                cy = st.get("caiyun") or {}
                sm = st.get("summary") or {}
                route = snap.get("route") or ""
                route_txt = f"，链路：{route}" if route else ""
                summary = (
                    f"羊毛中控台已打开：云端在线 {sm.get('up', 0)}/{sm.get('total', 0)}，"
                    f"移动云盘 {cy.get('clouds', 0)} 云朵{route_txt}（{snap.get('portal_url')}）"
                )
            else:
                summary = snap.get("error") or "羊毛中控台打开异常"
            return {"content": [{"type": "text", "text": summary}], "structuredContent": snap}

        if name == "wool_status":
            snap = fetch_snapshot(force=bool(args.get("force", True)))
            return {"content": [{"type": "text", "text": format_status_text(snap)}]}

        if name == "wool_panel_action":
            act = str(args.get("action") or "refresh")
            if act == "refresh":
                snap = fetch_snapshot(force=bool(args.get("force", True)))
                return {"content": [{"type": "text", "text": "ok"}], "structuredContent": snap}

            if act == "visit":
                iid = str(args.get("id") or "").strip()
                if iid:
                    try:
                        res, _ = _http_json("POST", "/api/visit", {"id": iid}, timeout=5.0)
                        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"ok": True, "visits": res.get("visits") or {}}}
                    except Exception as exc:
                        return {"content": [{"type": "text", "text": str(exc)}], "structuredContent": {"ok": False, "error": str(exc)}}
                return {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"ok": True}}

            if act == "open_url":
                ok, msg = open_external_url(str(args.get("url") or ""))
                return {"content": [{"type": "text", "text": msg}], "structuredContent": {"ok": ok, "notice": msg if ok else "", "error": "" if ok else msg}}

            if act == "save_config":
                cfg = args.get("config")
                if not isinstance(cfg, dict) or not isinstance(cfg.get("groups"), list):
                    return {"content": [{"type": "text", "text": "无效配置"}], "structuredContent": {"ok": False, "error": "配置格式无效"}}
                _http_json("POST", "/api/config", cfg, timeout=10.0)
                snap = fetch_snapshot(force=True)
                snap["notice"] = "配置已同步保存到中控台服务端"
                return {"content": [{"type": "text", "text": "ok"}], "structuredContent": snap}

        return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
    except Exception as exc:
        return {"content": [{"type": "text", "text": f"羊毛中控台插件异常: {exc}"}], "isError": True}


def send(msg: dict) -> None:
    payload = json.dumps(msg, ensure_ascii=False) + "\n"
    with _SEND_LOCK:
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except BrokenPipeError:
            pass


def _handle_tool_call_async(req_id, tool_name: str, tool_args: dict) -> None:
    try:
        result = handle_tool_call(tool_name, tool_args)
        send({"jsonrpc": "2.0", "id": req_id, "result": result})
    except Exception as exc:
        sys.stderr.write(f"[wool-portal] error in {tool_name}: {exc}\n{traceback.format_exc()}\n")
        sys.stderr.flush()
        send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"插件异常: {exc}"}], "isError": True},
            }
        )


def main() -> None:
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=6)
    try:
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue

            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params") or {}

            try:
                if method == "initialize":
                    send(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                                "capabilities": {"tools": {}, "resources": {}},
                                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                            },
                        }
                    )
                elif method == "notifications/initialized":
                    continue
                elif method == "ping":
                    send({"jsonrpc": "2.0", "id": req_id, "result": {}})
                elif method == "tools/list":
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
                elif method == "tools/call":
                    executor.submit(
                        _handle_tool_call_async,
                        req_id,
                        params.get("name", ""),
                        params.get("arguments") or {},
                    )
                elif method == "resources/list":
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": RESOURCES}})
                elif method == "resources/read":
                    uri = params.get("uri", "")
                    if uri == APP_URI:
                        html = PANEL_HTML_PATH.read_text(encoding="utf-8")
                        send(
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {
                                    "contents": [
                                        {
                                            "uri": APP_URI,
                                            "mimeType": APP_MIME,
                                            "text": html,
                                            "_meta": {"ui": {"prefersBorder": False}},
                                        }
                                    ]
                                },
                            }
                        )
                    else:
                        send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": f"Unknown URI: {uri}"}})
                elif req_id is not None:
                    send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
            except Exception as exc:
                sys.stderr.write(f"[wool-portal] request error ({method}): {exc}\n")
                sys.stderr.flush()
                if req_id is not None:
                    send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": f"Internal error: {exc}"}})
    finally:
        executor.shutdown(wait=True)
        _close_tunnel()


if __name__ == "__main__":
    main()
