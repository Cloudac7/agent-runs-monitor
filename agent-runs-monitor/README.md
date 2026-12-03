# agent-runs-monitor

在 Herdr 右侧面板里查看 Claude Code、Gemini（`agy`）、Codex CLI 三类会话派出的内置子代理与外部 agent（`codex-run`、`agy-run`、`claude-run`）的实时工作情况。

- 规格与验收：`docs/SPEC.md`
- CLI：`bin/agent-runs ls|show|stop|hook`（Python 3.9+，只用标准库）
- MCP 服务器：`bin/agent-runs-mcp`（Python 3.9+ 纯标准库 stdio 服务 + `~/.config/agent-runs/runners.json` 自定义 CLI 接入）
- 包装脚本：`scripts/codex-run`、`scripts/agy-run`、`scripts/claude-run`、`scripts/agent-run-registry.sh`（支持 `-T 标题`，运行登记在 `~/.cache/agent-runs/_registry/`）
- Herdr mod：`herdr/agent-runs/`
- 设计稿与审查记录：`design/`

## 安装 / 卸载

```sh
./install.sh             # 软链包装脚本与 CLI/MCP 到 ~/.local/bin（并保留 ~/.claude/scripts 软链），复制 mod 到 ~/.config/herdr-app/mods，登记三端 hook
./install.sh --mcp       # 同上，并向本机 Claude / Gemini / Codex 注册 agent-runs MCP 服务
./install.sh --uninstall # 恢复安装前的包装脚本，去掉软链、三端 hook 与 MCP 配置
```

安装用软链改名替换包装脚本，正在运行的 `codex-run` / `agy-run` / `claude-run` 不受影响。三端 hook 对新开的会话生效：`SessionStart` 把会话对应到 Herdr 终端，子代理相关 hook 让面板立即刷新。已在运行的 Claude 会话仍会从 `~/.claude/sessions` 自动发现。

> **Codex CLI Hook 信任提示**：Codex CLI 首次加载 `~/.codex/hooks.json` 里的新增 hook 时会弹出一次信任/同意确认，**必须同意该 hook 后**，`SessionStart` 才会把 Codex 会话登记并绑定到对应的 Herdr 终端。未同意前（或安装前已开启的 Codex 会话），其派出的子代理仍可通过 `~/.codex/state_5.sqlite` 正确归属到该会话，但该会话不会绑定终端（无法在面板的“本会话”视图自动绑定，也无法点击“跳转终端”）；同意后重开或恢复会话即恢复正常。

## MCP 服务器（接入更多 CLI / IDE）

运行 `./install.sh --mcp` 可直接向本机 Claude Code、Gemini（`agy`）与 Codex CLI 注册 `agent-runs` stdio MCP 服务；暴露 `list_backends`、`run_agent`、`list_runs`、`get_run`、`wait_run`、`stop_run` 六个工具。

手动接入示例：

- **Claude Code / Gemini（`agy`） / Cursor / OpenCode**（`~/.claude.json` 或 `~/.gemini/config/mcp_config.json`）：

```json
{
  "mcpServers": {
    "agent-runs": {
      "command": "/Users/<you>/.local/bin/agent-runs-mcp",
      "args": []
    }
  }
}
```

- **Codex CLI**（`~/.codex/config.toml`）：

```toml
[mcp_servers.agent-runs]
command = "/Users/<you>/.local/bin/agent-runs-mcp"
args = []
```

### 接入自定义 CLI 工具（`~/.config/agent-runs/runners.json`）

除内置的 `codex`、`agy`、`claude` 外，可在 `~/.config/agent-runs/runners.json`（或 `$AGENT_RUNS_RUNNERS`）添加任意 CLI 工具，由 `agent-runs-mcp` 统一调起并纳入 Herdr 面板监控与停止控制：

```json
{
  "opencode": {
    "description": "OpenCode CLI non-interactive runner",
    "command": ["opencode", "run"],
    "model_flag": ["-m", "{model}"],
    "env": {}
  },
  "aider": {
    "description": "Aider CLI runner",
    "command": ["aider", "--yes", "--message", "{prompt}"],
    "model_flag": ["--model", "{model}"]
  }
}
```

## 测试

```sh
python3 -m unittest discover -s tests
```
