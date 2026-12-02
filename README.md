# agent-runs-monitor

在 Herdr 右侧面板里查看 Claude Code 派出的子代理与外部 agent（Codex via `codex-run`、Gemini via `agy-run`）的实时工作情况。

- 规格与验收：`docs/SPEC.md`
- CLI：`bin/agent-runs ls|show|hook`（Python 3.9+，只用标准库）
- 包装脚本：`scripts/codex-run`、`scripts/agy-run`、`scripts/agent-run-registry.sh`（新增 `-T 标题`，运行登记在 `~/.cache/agent-runs/_registry/`）
- Herdr mod：`herdr/agent-runs/`
- 设计稿与审查记录：`design/`

## 安装 / 卸载

```sh
./install.sh             # 软链到 ~/.claude/scripts、~/.local/bin、~/.config/herdr-app/mods，登记 Claude Code hook
./install.sh --uninstall # 恢复安装前的包装脚本，去掉软链和 hook
```

安装用软链改名替换包装脚本，正在运行的 codex-run / agy-run 不受影响。hook 对新开的 Claude 会话生效：SessionStart 把会话对应到 Herdr 终端，SubagentStart/SubagentStop 让面板在子代理开始和结束时立即刷新。已在运行的会话从 `~/.claude/sessions` 发现，子代理同样会显示，只是要等面板下一次轮询（最多 10 秒）。

## 测试

```sh
python3 -m unittest discover -s tests
```
