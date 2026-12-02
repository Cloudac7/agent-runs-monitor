# agent-runs-monitor

在 Herdr 右侧面板里查看 Claude Code 派出的子代理与外部 agent（Codex via `codex-run`、Gemini via `agy-run`）的实时工作情况。

- 规格与验收：`docs/SPEC.md`
- CLI：`bin/agent-runs ls|show|hook`
- 包装脚本：`scripts/codex-run`、`scripts/agy-run`（安装后由 `~/.claude/scripts/` 软链到这里）
- Herdr mod：`herdr/agent-runs/`
- 安装：`./install.sh`

测试：`python3 -m unittest discover -s tests`
