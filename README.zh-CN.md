# herdr-agents

[English](README.md) | 简体中文

两个和编程 agent 相关的 [Herdr](https://herdr.dev) 扩展，放在一个仓库里。

| 目录 | 内容 | 许可证 |
|---|---|---|
| [`agent-runs-monitor/`](agent-runs-monitor/) | **Agent 运行**面板：实时显示编程 agent 分派出去的工作（Claude Code 子代理、Codex CLI、agy/Gemini 和其他 CLI）；另有调起这些工作的 `codex-run`、`agy-run`、`agent-run`、`claude-run` 包装脚本，以及 `agent-runs` 命令。原为 `agent-runs-monitor` 仓库，历史完整保留。 | MIT |
| [`agent-usage/`](agent-usage/) | **额度挂件**：侧栏显示各 agent 的额度，对话框显示 token 花在了哪里。改自 [Herdr Power Tools](https://github.com/stefanoginella/herdr-powertools) 的 agent-usage mod：每个 agent 可选显示 5 小时额度、周额度、两者或不显示；修正了 Claude、Codex、Gemini、AGY 的读数；界面为中文。附带一个记录 Claude 额度的 Claude Code 状态栏脚本。 | Apache-2.0 |

## 安装

```sh
git clone https://github.com/Cloudac7/herdr-agents.git
cd herdr-agents
```

**Agent 运行**：运行 `agent-runs-monitor/install.sh`。它会改动哪些地方、怎样改由 Herdr 安装，见[它的 README](agent-runs-monitor/README.zh-CN.md#安装)。

**额度挂件**：它取代 Power Tools 自带的 `agent-usage` mod，两者只装一个。

```sh
rsync -a --exclude .DS_Store agent-usage/mods/agent-usage/ ~/.config/herdr-app/mods/agent-usage/
mkdir -p ~/.claude/statusline && cp agent-usage/statusline/cache-limits.mjs ~/.claude/statusline/
```

然后在 Herdr 布局的侧栏块里加上 `{"mod": "agent-usage", "props": {"role": "side"}}`，并在 `~/.claude/settings.json` 里设置 `"statusLine": {"type": "command", "command": "node ~/.claude/statusline/cache-limits.mjs"}`。Herdr 会自动重新加载 mod。

## 测试

```sh
(cd agent-runs-monitor && python3 -m unittest discover -s tests)
node --test agent-usage/mods/agent-usage/*.test.mjs agent-usage/statusline/*.test.mjs
```

## 许可证

`agent-runs-monitor/` 采用 MIT 许可证（[LICENSE](agent-runs-monitor/LICENSE)）。`agent-usage/` 采用 Apache License 2.0（[LICENSE](agent-usage/LICENSE)）；从 Herdr Power Tools 取用了什么、改了什么，见 [NOTICE](agent-usage/NOTICE)。
