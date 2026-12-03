# agent-runs-monitor

在 Herdr 右侧面板里查看 Claude Code、Gemini（`agy`）、Codex CLI 三类会话派出的内置子代理与外部 agent（`codex-run`、`agy-run`、`claude-run`）的实时工作情况。

- 规格与验收：`docs/SPEC.md`
- CLI：`bin/agent-runs ls|show|hook`（Python 3.9+，只用标准库）
- 包装脚本：`scripts/codex-run`、`scripts/agy-run`、`scripts/claude-run`、`scripts/agent-run-registry.sh`（支持 `-T 标题`，运行登记在 `~/.cache/agent-runs/_registry/`）
- Herdr mod：`herdr/agent-runs/`
- 设计稿与审查记录：`design/`

## 安装 / 卸载

```sh
./install.sh             # 软链包装脚本与 CLI 到 ~/.local/bin（并保留 ~/.claude/scripts 软链），复制 mod 到 ~/.config/herdr-app/mods，登记三端 hook
./install.sh --uninstall # 恢复安装前的包装脚本，去掉软链和三端 hook
```

安装用软链改名替换包装脚本，正在运行的 `codex-run` / `agy-run` / `claude-run` 不受影响。三端 hook 对新开的会话生效：`SessionStart` 把会话对应到 Herdr 终端，子代理相关 hook 让面板立即刷新（注：Codex 首次启用新增 hook 时会提示一次信任确认）。已在运行的 Claude 会话仍会从 `~/.claude/sessions` 自动发现。

## 测试

```sh
python3 -m unittest discover -s tests
```
