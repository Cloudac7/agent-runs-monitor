# agent-runs-monitor

在 Herdr 右侧面板里查看 Claude Code、Gemini（`agy`）、Codex CLI 三类会话派出的内置子代理与外部 agent（`codex-run`、`agy-run`、`claude-run`，以及用 `agent-run` 调起的其他 CLI，如 opencode）的实时工作情况。

- 规格与验收：`docs/SPEC.md`
- CLI：`bin/agent-runs ls|show|stop|digest|hook`（Python 3.9+，只用标准库）
- 包装脚本：`scripts/codex-run`、`scripts/agy-run`、`scripts/claude-run`、通用的 `scripts/agent-run`（声明在 `scripts/runners.json`）、`scripts/agent-run-registry.sh`（支持 `-T 标题`，运行登记在 `~/.cache/agent-runs/_registry/`）
- Herdr mod：`herdr/agent-runs/`
- 设计稿与审查记录：`design/`

## 安装 / 卸载

```sh
./install.sh             # 软链包装脚本与 CLI 到 ~/.local/bin（并保留 ~/.claude/scripts 软链），复制 mod 到 ~/.config/herdr-app/mods，登记三端 hook
./install.sh --uninstall # 恢复安装前的包装脚本，去掉软链与三端 hook
```

安装用软链改名替换包装脚本，正在运行的 `codex-run` / `agy-run` / `claude-run` 不受影响。早先版本的 MCP 服务端已移除：安装或卸载时会去掉它的软链，以及 `install.sh --mcp` 向 Claude / Gemini / Codex 写入的、指向它的 `agent-runs` 登记（同名但指向别处的、Codex 里改过命令或缺结束标记的区块都不动）。三端 hook 对新开的会话生效：`SessionStart` 把会话对应到 Herdr 终端，子代理相关 hook 让面板立即刷新。已在运行的 Claude 会话仍会从 `~/.claude/sessions` 自动发现。

> **Codex CLI Hook 信任提示**：Codex CLI 首次加载 `~/.codex/hooks.json` 里的新增 hook 时会弹出一次信任/同意确认，**必须同意该 hook 后**，`SessionStart` 才会把 Codex 会话登记并绑定到对应的 Herdr 终端。未同意前（或安装前已开启的 Codex 会话），其派出的子代理仍可通过 `~/.codex/state_5.sqlite` 正确归属到该会话，但该会话不会绑定终端（无法在面板的“本会话”视图自动绑定，也无法点击“跳转终端”）；同意后重开或恢复会话即恢复正常。

## 调起其他 CLI：`agent-run`

```sh
agent-run --list                                        # 已声明的 runner 及是否已安装
agent-run opencode -C "$PWD" -T "标题" "任务……"           # 默认模式：按 opencode 自己的权限配置
agent-run opencode -C "$PWD" --mode plan -f brief.md    # 只读（plan agent）；--mode auto 自动批准权限
agent-run opencode -C "$PWD" -m provider/model -e high "任务……"   # 即 -m provider/model#high（opencode 的 variant）
agent-run opencode -C "$PWD" -m provider/model -r ses_… "继续……"
```

产物、登记、stdout 结束输出与 `codex-run` 等一致，面板和 `agent-runs ls/show/stop` 照常可用。opencode 实际所用的模型与推理强度（含没给 `-m` 时的默认模型）从它自己的会话库读出，显示在面板里；没指定 variant 时显示「默认强度」。接入新的 CLI 不需要写脚本：在 `~/.config/agent-runs/runners.json`（或 `$AGENT_RUNS_RUNNERS`）里声明它的命令行写法与输出格式（`claude` stream-json、`opencode` JSON 或纯文本 `text`），字段见 `docs/SPEC.md` 1.4。例如一个从标准输入读提示、输出纯文本的工具：

```json
{"mytool": {"description": "My tool", "command": ["mytool", "--non-interactive"], "prompt": "stdin",
            "model": ["--model", "{}"], "parser": "text"}}
```

## 测试

```sh
python3 -m unittest discover -s tests
```
