# 羊毛中控台 — Antigravity 2.0 原生插件

把自托管的 [Wool Portal](https://github.com/Gushengyans/wool-portal) 封装为 Antigravity 2.0 原生 MCP App 插件，支持在左侧全局导航栏与右侧辅助面板 `+` 号菜单随时一键打开。

## 安装方式

1. 将本目录复制到 `~/.gemini/config/plugins/wool-portal/`：
   ```bash
   cp -R antigravity-plugin ~/.gemini/config/plugins/wool-portal
   chmod +x ~/.gemini/config/plugins/wool-portal/server.py
   ```
2. 编辑 `~/.gemini/config/plugins/wool-portal/mcp_config.json`，将 `WOOL_PORTAL_URL` 改为你的 Wool Portal 地址（如 `http://100.x.x.x:8888`）。
3. （可选）如果本机直连目标节点延迟较高，可开启 **SSH ControlMaster 跳板隧道**：
   - 将 `WOOL_JUMP_ENABLED` 设为 `"1"`
   - 填写 `WOOL_JUMP_HOST`（跳板机 IP）、`WOOL_JUMP_USER`、`WOOL_JUMP_KEY`（私钥路径，如 `~/.ssh/id_ed25519`）
4. 重启 Antigravity 或重载 MCP 服务，即可在侧边栏打开 **羊毛中控台**。
