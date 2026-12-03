# 羊毛中控台（Wool Portal）

一个**零第三方依赖、轻量自托管**的个人服务与自动化脚本导航门户，单文件 Python 标准库后端 + 单页响应式前端，内存占用仅约 15 MB，适合 NAS、VPS、Tailscale 内网或家庭服务器一键部署。

## 核心特性

- **主次分明的高颜值界面**：重点分组（如「薅羊毛主力」）采用大规格主推卡片，次级服务紧凑网格排布；全套定制 SVG 图标，支持一键切换 **冰瓷浅色 / 石墨深色** 双主题。
- **实时服务探活**：后台并发探测各服务 HTTP/TCP 可达性与毫秒延迟，绿色状态灯一目了然，支持一键手动刷新。
- **常用直达自动置顶**：记录每次点击访问次数（落盘至 `visits.json`），高频项目自动浮到顶部快捷栏。
- **网页内可视化管理**：点右上角「添加项目」或悬浮卡片点编辑/删除，无需手改代码，修改原子写回 `services.json`。
- **高效快捷键与移动端适配**：支持 `⌘K` / `/` 全局搜索（按回车直达首个匹配项）；支持 iPhone Safari「添加到主屏幕」以独立图标打开。
- **移动云盘多账号通栏看板（可选）**：联动 `caiyun-fnos` 实时读取每个账号的备注、脱敏手机号、各自云朵数、今日新增增量、剩余有效期与 Token 异常告警，多号横排一目了然（未配置则自动隐藏，零报错）。
- **Antigravity 2.0 原生可视化插件**：内置 [`antigravity-plugin/`](antigravity-plugin/) 目录，支持在 Antigravity 左侧栏与右侧辅助面板 `+` 号随时打开中控台，内置可选 **SSH ControlMaster 跳板隧道** 加速与断线自动重建。

---

## 快速开始（任选一种）

### 方式一：Python 直接运行（最轻，无需安装任何 pip 包）

要求 Python 3.10+：

```bash
git clone https://github.com/Gushengyans/wool-portal.git
cd wool-portal

# 首次运行会自动从 services.example.json 复制生成 services.json
PORTAL_HOST=0.0.0.0 PORTAL_PORT=8888 python3 app.py
```

浏览器打开 `http://<你的IP>:8888`，直接在页面右上角点 **「添加项目」** 或悬浮卡片编辑改成你自己的服务地址即可。

### 方式二：Docker Compose 一键部署（推荐）

```bash
git clone https://github.com/Gushengyans/wool-portal.git
cd wool-portal

# 默认仅监听 127.0.0.1:8888；局域网/Tailscale 访问请改为对应内网 IP
PORTAL_BIND=0.0.0.0 PORTAL_PORT=8888 docker compose up -d --build
```

配置与访问记录持久化保存在 `./data/services.json` 和 `./data/visits.json`。

### 方式三：Linux systemd 开机自启

```bash
sudo git clone https://github.com/Gushengyans/wool-portal.git /opt/wool-portal
sudo cp /opt/wool-portal/deploy/wool-portal.service /etc/systemd/system/
# 按需修改 PORTAL_HOST（建议绑定 Tailscale IP 或局域网 IP）
sudo nano /etc/systemd/system/wool-portal.service
sudo systemctl daemon-reload
sudo systemctl enable --now wool-portal.service
```


### 方式四：安装 Antigravity 2.0 原生可视化插件

如果你使用 Google Antigravity，可直接把本仓库自带的 [`antigravity-plugin/`](antigravity-plugin/) 复制到 `~/.gemini/config/plugins/wool-portal/`，并在 `mcp_config.json` 中填入你的 `WOOL_PORTAL_URL`（可选开启 `WOOL_JUMP_ENABLED=1` 经 SSH 跳板机低延迟连接）。详见 [antigravity-plugin/README.md](antigravity-plugin/README.md)。

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `PORTAL_HOST` | `127.0.0.1` | 服务监听地址（建议仅绑定局域网或 Tailscale IP） |
| `PORTAL_PORT` | `8888` | 服务监听端口 |
| `PORTAL_DATA_DIR` | 程序所在目录 | `services.json` 与 `visits.json` 存放目录 |
| `PORTAL_TUNNEL_HOST` | 空（关闭） | 可选：需监测的代理/隧道主机地址（如 `172.28.0.1`） |
| `PORTAL_TUNNEL_PORT` | `0`（关闭） | 可选：需监测的代理/隧道端口（如 `10808`） |
| `PORTAL_TUNNEL_LABEL` | `出口隧道` | 可选：脉搏条显示的隧道名称（如 `上海移动隧道`） |
| `PORTAL_CAIYUN_ENV` | 空（关闭） | 可选：联动 `caiyun-fnos` 的 `.env` 路径，显示实时云朵数 |
| `PORTAL_CAIYUN_MYSQL_CONTAINER` | `caiyun-mysql` | 可选：移动云盘 MySQL 容器名 |

---

## 安全建议

- 本面板定位为**受信任的私有内网 / Tailscale / 家庭局域网导航页**，内置网页编辑接口未强制密码锁，请**不要直接暴露到公网**。
- 如需公网访问，请在前面套一层带鉴权的反向代理（如 Lucky / Nginx Basic Auth / Cloudflare Access）。
- `.gitignore` 已默认忽略 `services.json` 与 `visits.json`，二次提交时请勿将真实内网地址与凭据推入公开仓库。

## 许可

[MIT](LICENSE)
