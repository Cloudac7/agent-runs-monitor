# agent-runs-monitor

[English](README.md) | **中文**

一套用于 [Herdr](https://herdr.dev) 的实时监控面板，配套轻量的命令行工具和非交互包装脚本，用来查看 Claude Code、Codex CLI、Antigravity CLI（`agy`，Gemini）派出的内置子代理与外部后台智能体。当主控智能体把耗时较长的任务交给外部智能体或子代理时，你可以在同一个右侧边栏里实时看到每个运行的当前步骤、卡住告警、token 与速度、简报和结果，并直接跳转终端或干净地停止运行。

![Herdr 中的 Agent 运行面板](preview.png)

## 组成

- **CLI（`bin/agent-runs`）**：单文件 Python 3.9+ 工具（仅用标准库），汇总三端内置子代理与已登记的外部运行、检查进程存活与卡住状态，并支持停止外部运行（`ls`、`show`、`stop`、`digest`、`hook`）。
- **四个包装脚本（`scripts/`）**：
  - `codex-run` — 非交互调起 Codex CLI（`codex exec` / `codex exec review` / `codex exec resume`）
  - `agy-run` — 非交互调起 Antigravity CLI（`agy --print`，Gemini）
  - `claude-run` — 非交互调起 Claude Code（`claude -p`）
  - `agent-run` 与 `scripts/runners.json` — 按声明调起其他非交互 CLI 的通用脚本（内置 `opencode`，可在 `~/.config/agent-runs/runners.json` 扩展）
  - `agent-run-registry.sh` — 四个包装脚本共用的助手函数，负责原子登记、`-T` 标题提取、事件到达时间打标和信号转发
- **Herdr 面板（`mods/agent-runs/`）**：右侧停靠面板（`Agent 运行`，默认宽 380 px），所有数据只通过 `agent-runs --json` 获取；也支持展开为整页标签或把单个运行钉成浮窗。
- **三端 hook（Claude Code、Codex CLI、`agy`）**：`SessionStart` 将会话绑定到对应的 Herdr 终端（`$HC_TERMINAL_ID`），子代理相关 hook（`SubagentStart` / `SubagentStop` / `PostToolUse`）触发目录监听让面板立即刷新。

## 运行要求

- **操作系统**：在 **macOS** 上开发和测试，其他平台尚未验证（面板打开目录/文件调用了 macOS 的 `open`，包装脚本用 macOS 自带的 `/usr/bin/perl` 记录事件到达时间与超时，CLI 和安装脚本依赖 BSD 风格的 `ps` 与 `mv -h`）。
- **Herdr**：使用右侧面板与终端绑定需要 Herdr。（CLI 和包装脚本本身也可以不依赖 Herdr 单独使用。）
- **基础依赖**：`bash`（兼容 macOS 自带 bash 3.2）、`jq`、**Python 3.9+**（只用标准库，无需 `pip` 安装依赖）。
- **智能体 CLI（各自可选）**：Claude Code（`claude`）、Codex CLI（`codex`）、Antigravity CLI（`agy`）、OpenCode（`opencode`）。装了哪个就支持哪个，互不依赖。

## 安装

### 方式一：通过 Herdr 安装

在 Herdr 中让它的 agent 添加本 mod，并给出本目录在 GitHub 上的地址（本面板是 `herdr-agents` 仓库里的 `agent-runs-monitor/` 目录）：

```text
https://github.com/Cloudac7/herdr-agents/tree/main/agent-runs-monitor
```

上架后也会在 [herdr.dev/mods](https://herdr.dev/mods) 列出。

本面板依赖 `agent-runs` CLI、包装脚本和三端 hook，只复制 `mods/agent-runs/` 目录是不够的。[`RECIPE.md`](RECIPE.md) 会引导 Herdr 的 agent 先阅读 recipe 与仓库文件、检查是否已有同名 `agent-runs` mod 或非本仓库的 `~/.local/bin/agent-runs`、向你说明它运行的程序与读写的本地路径，再将仓库克隆到持久目录并运行 `./install.sh`（该脚本也会把 mod 复制进 Herdr）。

### 方式二：手动安装

```bash
git clone https://github.com/Cloudac7/herdr-agents.git
cd herdr-agents/agent-runs-monitor
./install.sh
```

请确认 `~/.local/bin` 已在你的 `PATH` 中，并保留克隆下来的仓库目录（CLI 和包装脚本是软链到该目录的，删除仓库会导致命令失效）。`./install.sh` 支持重复执行——以后 `git pull` 更新代码后重新运行，即可刷新复制到 Herdr 里的 mod 文件，或为新装的 CLI 补齐 hook。

### 安装脚本做了什么

1. **创建所需目录**：`~/.local/bin`、`~/.claude/scripts/.agent-runs-backup`、`~/.cache/agent-runs/_registry/runs` 与 `~/.cache/agent-runs/_registry/sessions`。（注：创建备份目录会一并建出 `~/.claude/scripts/`，即便本机尚未安装 Claude Code。）
2. **软链四个包装脚本**：将 `codex-run`、`agy-run`、`claude-run`、`agent-run` 软链到 `~/.local/bin/` 与 `~/.claude/scripts/`。若目标路径原有文件或软链，会先备份到 `~/.claude/scripts/.agent-runs-backup`，并用软链改名原子替换，不影响正在运行的包装脚本。
3. **软链 CLI**：将 `bin/agent-runs` 软链到 `~/.local/bin/agent-runs`。（若从更早版本升级，会顺带清理已移除的旧版 `agent-runs-mcp` 软链与配置。）
4. **复制 Herdr mod**：若 `${HERDR_APP_HOME:-~/.config/herdr-app}/mods` 存在，将 `mod.json`、`main.js`、`icon.svg` 复制到 `${HERDR_APP_HOME:-~/.config/herdr-app}/mods/agent-runs/`（Herdr 不识别软链的 mod 目录；注意目标目录里已有的同名文件会被直接覆盖、不做备份）。新装的 mod 在 Herdr 下次启动时会自动停靠到右侧，也可在命令面板搜索 `Agent 运行` 打开；未安装 Herdr 时跳过此步。
5. **登记三端 hook**（修改前先备份原配置文件）：
   - **Claude Code**（`~/.claude/settings.json`）：加入 `SessionStart`、`SubagentStart`、`SubagentStop` hook（文件不存在时新建）。对新开会话生效；安装前已在运行的 Claude 会话仍会通过 `~/.claude/sessions` 自动发现。
   - **Gemini / `agy`**（`~/.gemini/config/hooks.json`）：若 `~/.gemini` 存在，写入 `"agent-runs-monitor"` 项，包含 `SessionStart` 与 `PostToolUse`（`invoke_subagent|swarm`）。
   - **Codex CLI**（`~/.codex/hooks.json`）：若 `~/.codex` 存在，加入 `SessionStart` 与 `SubagentStop` hook。

### 卸载

```bash
./install.sh --uninstall
```

卸载会删除 `~/.local/bin/agent-runs` 软链，恢复安装前备份的包装脚本或软链（原先不存在的则直接删除软链），从安装时的 Herdr mod 目录（`${HERDR_APP_HOME:-~/.config/herdr-app}/mods/agent-runs/`，未设置 `HERDR_APP_HOME` 时自动沿用安装记录的路径）删除复制的文件及 Herdr 生成的类型文件 `gpui-kit.d.ts` / `jsconfig.json`（目录为空时一并删除），并从 `~/.claude/settings.json`、`~/.gemini/config/hooks.json`、`~/.codex/hooks.json` 中仅移除本项目添加的 hook（若配置文件由 `./install.sh` 新建且清理后为空，则一并删除）。

`~/.cache/agent-runs/` 下的登记信息与运行产物会保留，如需彻底清理请手动删除。

## 首次使用须知

### 1. 同意 Codex CLI 的 Hook 信任提示

Codex CLI 首次从 `~/.codex/hooks.json` 加载新增 hook 时，会弹出一次信任确认。**必须同意该 hook**，`SessionStart` 才会把 Codex 会话登记并绑定到所在的 Herdr 终端。

在同意之前（或安装前已经开启的 Codex 会话），其派出的内置子代理仍会通过 `~/.codex/state_5.sqlite` 正确归属到该会话，但会话不会绑定终端（`terminal` 为 `null`）——面板的「本会话」视图无法自动绑定它，也无法点击「跳转终端 ↗」。同意后重开或恢复会话即恢复正常。

### 2. 用 `codex --no-daemon` 启动 Codex 交互界面

在终端里启动 Codex 交互界面时，建议加上 `--no-daemon`，例如在 `~/.zshrc` 里设置别名：

```bash
alias codex='codex --no-daemon'
```

原因如下：

- 直接运行 `codex` 会连到 Codex 共享的 `app-server` 守护进程，`SessionStart` hook 会在守护进程里执行；
- hook 记下的是守护进程的 PID 以及它当初启动时所在的终端，导致面板把新开的 Codex 会话绑到错误的终端；
- Herdr 自带的 Codex 启动项本来就带有 `--no-daemon`；
- **注意**：`codex queue` 不接受 `--no-daemon`，设了上述别名后请用 `command codex queue ...` 调用。

## 用法

### Herdr 面板（`Agent 运行`）

面板支持三种形态：**右侧停靠面板**（默认宽 380 px）、**整页标签**（点标题栏 `⤢`，或在命令面板运行 `Agent 运行：整页查看`），以及只看单个运行的**独立浮窗**（点详情栏 `⧉`）。命令面板还提供 `Agent 运行：显示/隐藏右侧面板` 和 `Agent 运行：恢复右侧面板默认宽度`。

- **两个视图：「本会话」与「全部」**：
  - **「本会话」**（停靠面板默认视图）自动绑定并跟随当前聚焦 Herdr 终端里的活跃会话。如果该终端已退回空闲 shell 且没有运行中的智能体，不会错误绑定旧会话。
  - 对 Claude Code 会话，「本会话」会追踪 `/clear` 与 `/branch` 产生的会话来历：更早各段列在分隔线下方（`/clear 前` / `/branch 前`），只包含切换前启动的运行；仍在运行、切换后才结束、异常中断或置顶的项保持展开，切换前已结束的项折叠为 `已结束 N 项 ▸`。
  - 当前会话尚无运行记录，但同一终端里更早的另一段对话有运行时，下方会给出「查看该会话」入口一键固定查看。
  - **「全部」**按会话分组列出所有终端与会话（显示项目/目录、主控类型 `Claude` / `Gemini` / `Codex`、终端编号与会话短 ID）。点击任意会话分组标题即可固定查看该会话；点标题旁的 `✕` 或切到其他终端即可恢复自动跟随。
- **状态汇总、筛选与历史**：
  - 顶部汇总条显示各状态数量（`运行中`、`疑似卡住`、`已完成`、`失败`、`已停止`），点击任意一项即可筛选，再点取消。
  - 默认展示未结束及最近 24 小时的运行，超出最近 4 条的已结束项折叠为 `更早结束的 N 项 ▸`，底部可切换 `显示全部历史`。
  - 共 8 种运行状态：`运行中`（`●`）、`重连中`（`↻`）、`暂无输出`（`○`）、`疑似卡住`（`!`：长时间无新事件、重连过久或连续 ≥ 3 次相同动作失败）、`已完成`（`✓`）、`失败`（`✗`）、`已停止`（`■`）与 `异常中断`（`✗`：进程已退出但未正常登记结束）。
- **详情区**：
  - 头部显示状态、原因、模型/模式/推理强度/沙箱，以及遥测条（耗时、步数、输入 token 与缓存命中率、输出 token 与估算 `tok/s`、推理 token）。
  - 四个标签页：`动态`（时间线，从旧到新，最多载入最近 200 步，停在底部时自动跟随；连续 ≥ 2 条已完成的只读/检索工具步折叠为卡片；`思考` 块可展开/折叠）、`简报`（Markdown 渲染）、`结果`（`final.md` 或最终回复 Markdown 渲染）和 `日志`（`stderr`，仅外部运行显示）。
- **常用操作**：
  - **跳转终端（`跳转终端 ↗`）与继续会话（`复制续接命令`）**：聚焦该会话所在的 Herdr 终端（仅在会话或其 `/clear` / `/branch` 接续会话当前活跃且终端仍存在时可点击）；点击会话分组标题（以及 `/clear 前`、`/branch 前` 历史段或空态历史会话提示）上的 `复制续接命令` 可复制交互式终端命令（如 `cd <dir> && claude --resume <id>`、`cd <dir> && codex resume --no-daemon <id>`、`cd <dir> && agy --resume <id>`），直接粘贴到终端即可继续该会话。会话仍在运行时不显示该入口，用 `跳转终端 ↗` 回到它即可。
  - **停止（`停止`）**：仅用于运行中的外部运行（内置子代理需在对应主控会话里中断）。采用二次确认（`停止` → `确认停止？`，发 `SIGTERM`）；超时未退出时会显示 `强制终止 (KILL)`，冻结并 `SIGKILL` 整棵进程树。
  - **打开与复制**：打开当前页对应文件（`prompt.md`、`final.md` 或 `stderr.log`，文件存在时显示）、`打开运行目录`、`复制目录路径`；对于可续接且已拿到会话 ID 的外部运行，点 `复制续接命令` 可选择复制「在终端中继续（交互）」（不带提示词占位）或「包装脚本续接（非交互）」命令。
- **面板侧非破坏性整理**（保存在 `localStorage` 的 `agent-runs.prefs` 中，不改动底层日志）：
  - **置顶（`★` / `☆`）**：固定在列表顶部，已结束的置顶项永不折叠。
  - **隐藏（`⊘` / `◉`）**：从当前视图隐藏而不删日志，底栏可随时切换显示或点 `全部恢复`。
  - **行内重命名（`✎`）**：设置仅在本面板生效的别名（最多 60 字符；回车保存、`Esc` 取消、清空恢复原标题）。
- **通知与 Dock 角标**：
  - 运行变为 `已完成`、`失败`、`异常中断` 或进入 `疑似卡住` 时发送 Herdr 通知（跳过前台内置子代理、主动停止的运行，以及 30 秒内结束的短运行）；点击通知会在新标签里打开该运行。
  - Dock 角标显示当前处于 `疑似卡住` 状态的运行数量。

### 包装脚本

四个包装脚本共用一套参数：`-C DIR`（工作目录）、`-T TITLE`（标题，最多 60 字符；省略时依次取审查模式的 `审查 <目标>`、正文首个 `#` Markdown 标题或首行）、`-m MODEL`、`-e EFFORT`、`-f FILE|-`（从文件或标准输入读入提示，可与命令行提示同用）、`-r ID|last`（续接会话）、`-o DIR`（指定产物目录）、`--no-preamble`、`--dry-run` 与 `-h`。（在 `agent-run` 中，`-m`、`-e`、`-r` 仅在目标 runner 声明了对应字段时接受。）

每次运行会在产物目录生成 `prompt.md`、`events.jsonl`、`events.times`、`stderr.log`、`final.md`、`session.txt`（`agy-run` 另含 `agy.log`），结束时向 stdout 打印退出码、`run_dir`、`session`（可续接时附带续接命令）以及 `final.md` 全文。脚本默认会在提示末尾附一段非交互运行说明，约束外部智能体不要中途提问、将应由主控裁决的事项列在 `Pending decisions` 后停止（`codex-run --review` 自动关闭此附注；也可手动加 `--no-preamble` 关闭）。无人值守的 `agy` 会拒绝一切需要授权的操作，之后可能没有答复却以 0 退出；`agy-run` 把这种运行按失败报，退出码 4。

```bash
# Codex：从简报文件启动任务，指定标题和输出目录
codex-run -C "$PWD" -T "后端：实现 API" -f ~/runs/task1/brief.md -o ~/runs/task1/codex

# Codex：用更快的模型做只读核查
codex-run -C "$PWD" -m gpt-6.2-sol -e medium -s read-only -T "核查 DOI" \
  "核查 refs.bib 中每条 DOI 是否真实存在，列出有问题的条目"

# Codex：代码审查模式（目标支持基准分支名、uncommitted 或 commit:<SHA>）
codex-run -C "$PWD" --review main

# agy（Gemini）：只读方案模式
agy-run -C "$PWD" --mode plan -T "独立方案" -f ~/runs/task1/brief.md

# agy（Gemini）：续接同一工作目录下最近一次会话
agy-run -C "$PWD" -r last "继续上一轮：把商定的修改落实到代码里"

# Claude Code：非交互调起（例如由其他智能体或脚本调用）
claude-run -C "$PWD" --mode plan -T "并发审查" "通读 src/，排查潜在竞态条件"

# agent-run：查看已声明的 runner 及安装状态
agent-run --list

# agent-run：以只读 plan 模式运行 OpenCode，或指定模型与强度 variant
agent-run opencode -C "$PWD" --mode plan -T "通读 src/" "通读 src/，指出最可能出错的三处"
agent-run opencode -C "$PWD" -m provider/model -e high -T "修复解析器" "修复解析器的边界问题"
```

### `agent-runs` 命令行

```bash
# 列出未结束及最近 24 小时的运行（默认制表符表格，加 --json 输出 JSON）
agent-runs ls
agent-runs ls --json --terminal t2x
agent-runs ls --session <session-id>
agent-runs ls --since 7d          # 支持 30m、24h、7d；用 --all 查全部历史
agent-runs ls --quiet-after 180 --stall-after 600 --reconnect-stall 180

# 查看单个运行详情（元数据、遥测、时间线步骤、简报/结果预览、stderr 末尾）
agent-runs show <run-id>
agent-runs show <run-id> --json --events 200

# 停止运行中的外部智能体（默认 SIGTERM 等待 5 秒；内置子代理会拒绝）
agent-runs stop <run-id>
agent-runs stop <run-id> --force --timeout 0   # 立即冻结并 SIGKILL 整棵进程树

# 供 agent-run 与三端 hook 调用的内部子命令
agent-runs digest <claude|opencode|text> <events.jsonl> [--session-db PATH] [--since MS]
agent-runs hook <session-start|ping|agy-session-start|agy-ping|codex-session-start>
```

运行测试（仅使用标准库 `unittest`，无需额外依赖）：

```bash
python3 -m unittest discover -s tests
```

## 默认配置

下表按 `scripts/` 源码列出各包装脚本的默认配置。其中的模型名（`gpt-6.2-astra`、`gpt-6.2-sol`、`gemini-4-neon-xhigh`）是作者自己的默认选择，均可按需通过命令行参数、环境变量或修改脚本替换。

| 包装脚本 | 默认模型 | 默认推理强度 | 模式 / 沙箱 | 网络与搜索 | 覆盖参数与环境变量 |
|---|---|---|---|---|---|
| `codex-run` | `gpt-6.2-astra` | `max`（`low`\|`medium`\|`high`\|`xhigh`\|`max`\|`ultra`） | `workspace-write`（`read-only`\|`workspace-write`\|`danger-full-access`） | `workspace-write` 下默认开网；默认开 live web search | `-m` / `$CODEX_RUN_MODEL`、`-e` / `$CODEX_RUN_EFFORT`、`--tier`（沿用 `~/.codex/config.toml`）、`-s`、`--no-net`、`--no-web`、`--add-dir`、`-i` |
| `codex-run --review` | `gpt-6.2-sol` | `high` | `read-only`（自动关闭非交互附注） | 默认开 live web search；`read-only` 下不附加 `workspace-write` 联网配置 | `-m` / `$CODEX_RUN_REVIEW_MODEL`、`-e` / `$CODEX_RUN_REVIEW_EFFORT`、`--tier`、`-s`、`--no-web` |
| `agy-run` | `gemini-4-neon-xhigh`（即 `gemini-4-neon-<EFFORT>`） | `xhigh`（`low`\|`medium`\|`high`\|`xhigh`） | `--mode auto`（`auto`\|`accept-edits`\|`plan`）；终端沙箱默认关，`plan` 下自动开，命令在沙箱里直接执行（能读工作区，不能写，不联网）；时限 `0`（不限） | 沿用 `agy` 自身默认 | `-e`（Neon 档位）、`-m` / `$AGY_RUN_MODEL`（完整模型 ID，覆盖 `-e`）、`--mode`、`--sandbox`、`--yolo`、`--add-dir`、`-t` |
| `claude-run` | 沿用 Claude Code 自身配置 | `high`（`low`\|`medium`\|`high`\|`xhigh`\|`max`） | `--mode auto`（`auto`\|`acceptEdits`\|`plan`\|`dontAsk`\|`bypassPermissions`\|`manual`）；附带 `--permission-prompts none` | 沿用 Claude Code 自身默认 | `-m` / `$CLAUDE_RUN_MODEL`、`-e` / `$CLAUDE_RUN_EFFORT`、`--mode`、`--yolo`、`--add-dir` |
| `agent-run opencode` | 沿用 OpenCode 自身配置 | 模型默认（OpenCode variant） | `--mode default`（`default`\|`auto`\|`plan`）；使用 `--standalone` | 沿用 OpenCode 自身默认 | `-m provider/model`（或 `provider/model#<variant>`）、`-e <variant>`（须与 `-m` 同给）、`--mode`、`-a ARG` |

### 为什么这样选，以及如何修改

这套默认配置对应作者的多智能体协同工作流（详见 [docs/PRACTICE.zh-CN.md](docs/PRACTICE.zh-CN.md)）：

- **Codex**：`gpt-6.2-astra` 配合 `max` 用于深度调研、判断、推导审查和成块后端实现；`gpt-6.2-sol` 配合 `medium` / `high` 用于检索、机械核查与代码审查（因此 `--review` 默认用它）。遇到难题时可用 `-e ultra`（最高推理强度并自动委派子任务）；`--tier` 用于覆盖 `service_tier`（例如 `priority` 对应 Fast 模式，未指定时沿用 `~/.codex/config.toml`）。
- **agy（Gemini）**：默认选用 Gemini 4 Neon 系列（`gemini-4-neon-xhigh`），调档位用 `-e low|medium|high|xhigh`，换其他模型用 `-m`（可用 `agy models` 查看列表）。注意：如果环境变量 `$AGY_RUN_MODEL` 已设置，它会优先于 `-e`，此时需要用 `-m` 显式覆盖或取消该环境变量。
- **`claude-run` 与 `agent-run opencode`**：沿用各自 CLI 的默认模型配置。

如需长期修改默认值，可在 shell 配置中导出上述环境变量，或在 `~/.config/agent-runs/runners.json` 覆盖对应 runner，也可直接编辑 `scripts/` 里的脚本。

### `codex-run` 的代理处理（`NO_PROXY`）

当 `NO_PROXY` 与 `no_proxy` 都为空时，`codex-run` 会把两者都设为 `*`，让 Codex 自身直连，不走继承来的 `HTTP(S)_PROXY`。

- **原因**：Claude Code 启动子进程时会把自身环境里的 `HTTP(S)_PROXY` 传下去，而 Codex 的 Responses WebSocket 经由部分代理或网络中继可能无法连通（报错 `failed to connect to Responses WebSocket`）。
- **如何让 Codex 走代理**：先配置好 `HTTP(S)_PROXY`，再把 `NO_PROXY`（或 `no_proxy`）设为不匹配 Codex 端点的非空排除列表，例如 `NO_PROXY=localhost`（不要设为 `*`）。非空值会阻止 `codex-run` 注入 `*`，而列表里匹配到的主机仍会直连。
- **对 Codex 内部执行命令的影响**：如果 `~/.codex/config.toml` 配置了 `shell_environment_policy.inherit = "core"`，Codex 不会把这里的代理变量传给它执行的 shell 命令；如果使用 `inherit = "all"`（Codex 默认值）且希望内部命令走代理，请在 `shell_environment_policy.set` 里同时配置 `NO_PROXY` 与 `no_proxy`（`curl` 等工具优先读小写 `no_proxy`）。

### 运行产物、登记目录与 `runners.json`

- **运行产物目录**：默认位于 `~/.cache/agent-runs/<工具>-<YYYYmmdd-HHMMSS>-<pid>/`。单次可用 `-o DIR` 指定，全局根目录可用 `AGENT_RUNS_DIR` 覆盖。
- **登记目录**：默认位于 `~/.cache/agent-runs/_registry/`（包含 `runs/`、`sessions/`、`processes/` 与 ping 文件），不受 `-o` 和 `AGENT_RUNS_DIR` 影响，可用 `AGENT_RUNS_REGISTRY` 覆盖。
- **`runners.json`（供 `agent-run` 使用）**：
  - 内置声明位于脚本同级的 `scripts/runners.json`（内置 `opencode`）。
  - 用户声明位于 `~/.config/agent-runs/runners.json`（或 `$AGENT_RUNS_RUNNERS`）；同名 runner 时用户的整条配置覆盖内置配置。
  - 接入新 CLI 无需重写脚本，只需声明命令行写法和输出解析器（`claude`、`opencode` 或纯文本 `text`）。例如一个从标准输入读提示、输出纯文本的工具：

    ```json
    {
      "mytool": {
        "description": "My tool",
        "command": ["mytool", "--non-interactive"],
        "prompt": "stdin",
        "model": ["--model", "{}"],
        "parser": "text"
      }
    }
    ```

    完整字段定义见 [`docs/SPEC.md`](docs/SPEC.md) 第 1.4 节。

## 语言说明

Herdr 面板界面文字、包装脚本与 CLI 的提示/状态文本以及 [`docs/SPEC.md`](docs/SPEC.md) 目前仅有中文版本。

## 相关文档与许可证

- 多智能体协同实践：[English](docs/PRACTICE.md) | [中文](docs/PRACTICE.zh-CN.md)
- 规格与验收说明：[`docs/SPEC.md`](docs/SPEC.md)（中文）
- Herdr mod 配方：[`RECIPE.md`](RECIPE.md)
- 许可证：[MIT](LICENSE) — Copyright (c) 2026 Cloudac7
