# agent-runs-monitor 规格（v1.1：P1 数据层 + P2/P3 Herdr 面板）

目标：在 Herdr 右侧面板里看到 Claude Code、Gemini（`agy`）、Codex CLI 三类主控会话派出的所有 agent 的实时情况：
包括三端各自的内置子代理，以及通过包装脚本调起的外部 agent（`codex-run`、`agy-run`、`claude-run`）。

## 0. 组成与边界

| 部分 | 路径 | 说明 |
|---|---|---|
| 包装脚本 | `scripts/codex-run`、`scripts/agy-run`、`scripts/claude-run` | 非交互调起 Codex / agy / Claude CLI，统一运行登记、`-T` 标题、信号处理 |
| 登记助手 | `scripts/agent-run-registry.sh` | 三个包装脚本 `source` 的共用函数 |
| CLI | `bin/agent-runs` | Python 3.9+，只用标准库；单文件 |
| MCP 服务器 | `bin/agent-runs-mcp` | Python 3.9+，纯标准库 MCP stdio JSON-RPC 2.0 服务端与通用 CLI runner 执行器 |
| 测试 | `tests/` | `python3 -m unittest discover -s tests`；不依赖 pytest |
| Herdr mod | `herdr/agent-runs/` | `mod.json` + `main.js`（gpui-kit），只通过 CLI 取数据 |
| 安装 | `install.sh` | 软链包装脚本与 CLI/MCP 到 `~/.local/bin/`（并保留 `~/.claude/scripts/` 软链），复制 mod 到 `~/.config/herdr-app/mods/`，登记三端 hook；可选 `--mcp` 注册 MCP 配置 |

不变量：
- 包装脚本已有的参数、stderr 启动行、stdout 结束输出、`final.md`/`session.txt`/`events.jsonl` 的内容与格式**完全不变**。Claude 主控依赖它们。
- 登记失败（磁盘、权限、jq 出错）只向 stderr 打一行 `agent-runs: registry ...` 警告，不影响 agent 运行和退出码。这是本工具唯一的容错要求。
- `--dry-run` 不登记。

## 1. 登记目录

根目录：`$AGENT_RUNS_REGISTRY`，缺省 `~/.cache/agent-runs/_registry`（与 `AGENT_RUNS_DIR`、`-o` 无关）。

```
_registry/
  runs/<run_id>.json          外部 agent，每次运行一个
  sessions/<session_id>.json  主控会话（Claude / agy / Codex），由各自 SessionStart hook 写
  claude.ping / agy.ping      子代理开始/结束或 PostToolUse hook 触碰，只为唤醒面板的目录监听
```

所有写入都是"写同目录临时文件 → mv"，原子替换。时间一律为 epoch 毫秒（整数）。

### 1.1 `runs/<run_id>.json`

`run_id` = run_dir 的 basename 不可靠（`-o` 常给 `.../codex`），改为 `<kind>-<YYYYmmdd-HHMMSS>-<wrapper_pid>`。

```json
{
  "schema": 1,
  "run_id": "codex-20261202-153000-12345",
  "kind": "codex",                      // codex | agy | claude
  "mode": "exec",                       // codex: exec | review | resume；agy: auto | accept-edits | plan；claude: auto | acceptEdits | plan | dontAsk | bypassPermissions | manual
  "title": "后端：agent-runs CLI",
  "state": "running",                   // running | done | failed | killed
  "model": "gpt-6.2-astra",             // 可为 null（如 claude-run 未指定 -m 时沿用默认配置）
  "effort": "max",                      // 可为 null
  "sandbox": "workspace-write",         // codex 的沙箱；agy / claude 为 null
  "workdir": "/abs/path",
  "run_dir": "/abs/path",
  "review_target": null,                // codex --review 的目标，否则 null
  "resume_of": null,                    // -r 的值，否则 null
  "wrapper_pid": 12345,
  "wrapper_lstart": "Wed Dec  2 15:30:00 2026",   // ps -o lstart= -p $$ 原样
  "pgid": 12340,
  "child_pid": 12350,                   // codex/agy/claude 进程；启动后回填
  "started_at": 1796204400000,
  "ended_at": null,
  "exit_code": null,
  "signal": null,                       // "TERM" | "INT" | "HUP" | "KILL" | null
  "final_bytes": null,                  // 结束时 final.md 的字节数（运行目录可能被后续运行复用）
  "result_status": null,                // agy / claude 结束时 result 事件的状态；codex 为 null
  "external_session": null,             // 结束时从 session.txt 回填
  "claude_session": "34341b8f-...",     // $CLAUDE_CODE_SESSION_ID 或 null（保留兼容）
  "claude_pid": 60478,                  // $CLAUDE_PID 或 null
  "parent_host": "claude",              // claude | agy | codex | null（依次检测 $CLAUDE_CODE_SESSION_ID、$ANTIGRAVITY_CONVERSATION_ID、$CODEX_THREAD_ID）
  "parent_session": "34341b8f-...",     // 所属主控会话 id，无则 null
  "hc_terminal": "t2x"                  // $HC_TERMINAL_ID 或 null
}
```

状态写入时机：
- 启动：在 prompt.md 写好、命令即将执行时写 `state=running`（此时 child_pid 可为 null），子进程起来后立即回填 `child_pid`。
- 正常结束：`exit_code==0` → `done`，否则 `failed`；回填 `ended_at`、`exit_code`、`external_session`。
- 收到 TERM/INT/HUP：把信号转发给子进程，等它退出，写 `killed`、`signal`、`ended_at`，以 128+信号号退出。
  为此子进程改为后台启动 + `wait`（bash 在前台子进程运行时会推迟 trap）；stdin 仍是 `/dev/null`，重定向不变。
- SIGKILL 无法登记，由 CLI 推断为 `orphaned`（见 3.2）。

### 1.2 `-T TITLE`（三个脚本都支持）

标题缺省规则，依次取第一个非空者，截到 60 个字符：
1. `-T` 的值；
2. 审查模式：`审查 <target>`（如 `审查 main`、`审查 uncommitted`）；
3. 提示正文（命令行 + `-f` 文件，不含 preamble）里第一个 Markdown 标题行（`#` 开头，去掉 `#` 和空白）；
4. 提示正文的第一个非空行。

`usage()` 里加上 `-T` 的说明。

### 1.3 `sessions/<session_id>.json`

由三端各自的 `SessionStart` hook 写入：
- **Claude Code**（`~/.claude/settings.json`）：`agent-runs hook session-start`（stdin 含 `session_id`、`transcript_path`、`cwd`、`source`；stdout 为空）。另读 `~/.claude/sessions/<pid>.json` 补上 hook 装好前就在运行的会话。
- **Gemini（`agy`）**（`~/.gemini/config/hooks.json`）：`agent-runs hook agy-session-start`（stdin 为 camelCase JSON：`conversationId`、`cwd`、`workspacePaths`、`transcriptPath`；stdout 必须输出 `{}`）。另登记 `PostToolUse`（`matcher: "invoke_subagent|swarm"`）调用 `agent-runs hook agy-ping`（触碰 `agy.ping` 并输出 `{}`）。
- **Codex CLI**（`~/.codex/hooks.json`）：`agent-runs hook codex-session-start`（stdin 含 `session_id`/`thread_id`、`cwd`、`transcript_path`、`source`，缺省读 `$CODEX_THREAD_ID`；stdout 为空）。另登记 `SubagentStop` 调用 `agent-runs hook ping`。Codex CLI 首次使用新增 hook 时会提示确认/信任：**只有在用户同意该 hook 后**，`codex-session-start` 才会写入 `sessions/<session_id>.json` 并绑定 `hc_terminal`；未同意前（或安装前已启动的会话）不会有终端绑定（`terminal` 为 `null`，面板的 `本会话` 自动绑定与 `跳转终端` 不可用），不过其派出的内置子代理仍可通过 `state_5.sqlite` 正确归属到对应 Codex 会话。

`agy` / `codex` 的 hook 会沿父进程链向上查找长驻宿主进程（`agy` / `codex`）记入 `pid` / `lstart`（找不着时退回父进程 pid）。

```json
{
  "schema": 1,
  "host": "claude",                    // claude | agy | codex（旧记录缺省按 claude 处理）
  "session_id": "34341b8f-...",
  "transcript_path": "/Users/x/.claude/projects/<proj>/<sid>.jsonl",
  "subagents_dir": "/Users/x/.claude/projects/<proj>/<sid>/subagents",  // 仅 claude
  "cwd": "/abs/path",
  "source": "startup",                 // claude/codex 有；agy 无
  "claude_pid": 60478,                 // claude 写 claude_pid/claude_lstart；agy/codex 写 pid/lstart
  "claude_lstart": "Wed Dec  2 ...",
  "hc_terminal": "t2x",                // $HC_TERMINAL_ID 或 null
  "started_at": 1796204400000,         // 首次写入时间；同一 session 再次触发时保留
  "updated_at": 1796204400000
}
```

hook 永远退出 0；Claude / Codex hook 不向 stdout 输出，`agy-*` hook 始终向 stdout 输出 `{}`。三个包装脚本运行外部 agent 时设置 `AGENT_RUNS_EXTERNAL=1`，使 `SessionStart` hook 跳过向 `sessions/` 写入非交互外部会话记录，避免污染主控会话登记。

## 2. CLI：`agent-runs`

```
agent-runs ls   [--json] [--terminal T] [--session SID] [--since DUR | --all]
                [--quiet-after S] [--stall-after S] [--reconnect-stall S]
agent-runs show <id> [--json] [--events N]
agent-runs stop <id> [--force] [--timeout S] [--json]
agent-runs hook session-start          # Claude SessionStart（读 stdin，stdout 为空）
agent-runs hook ping                   # Claude SubagentStart/Stop、Codex SubagentStop
agent-runs hook agy-session-start      # agy SessionStart（读 stdin，stdout 输出 {}）
agent-runs hook agy-ping               # agy PostToolUse（触碰 agy.ping，stdout 输出 {}）
agent-runs hook codex-session-start    # Codex SessionStart（读 stdin，stdout 为空）
```

- `--since` 缺省 `24h`（支持 `30m`、`24h`、`7d`），按 `max(started_at, last_event_at)` 过滤；**未结束的永远列出**。`--all` 不过滤。
- `--terminal T`：只列所在终端为 T 的 run（见下文 `terminal`），Claude 子代理和外部 run 同一口径。
- 阈值缺省：`--quiet-after 180`、`--stall-after 600`、`--reconnect-stall 180`（秒）。
- 无 `--json` 时打印人读的表格（宽度随意，供 Claude 主控和人在终端里看）。
- `show` 的 id 不存在：stderr 报错，退出码 3。
- `stop <id>`：只停止登记在 `runs/<id>.json` 中的外部 run。先用 `ps` 核验 `wrapper_pid` 与 `wrapper_lstart`，防 PID 复用误杀。默认发送 `SIGTERM` 并等待最多 `--timeout` 秒（缺省 5）；退出返回 0，超时未退出返回 1（`已发送 SIGTERM，进程仍在退出中`）。带 `--force` 时，若 `--timeout 0` 直接升级，否则等待超时后复核 `lstart`，对同进程组的 `child_pid` 与 `wrapper_pid` 发 `SIGKILL` 并原子回填 `state=killed`、`signal=KILL`、`exit_code=137`。已结束或进程已不在的 run 幂等返回 0（`stopped: false`）；内置子代理拒绝停止并返回退出码 2；找不到 id 返回退出码 3。
- 排序：未结束的在前（按 started_at 升序），已结束的在后（按 ended_at 降序）。
- 性能：`ls` 每个事件文件只从尾部读（≤256 KiB）；尾部没有会话 id 时另读首行（≤64 KiB）；20 条记录、单个 events.jsonl 2 MiB 时 `ls --json` < 200 ms（本机）。

### 2.1 `ls --json` 输出

```json
{
  "now": 1796204460000,
  "thresholds": {"quiet_after": 180, "stall_after": 600, "reconnect_stall": 180},
  "sessions": [
    {"session_id": "...", "host": "claude", "hc_terminal": "t2x", "cwd": "/abs", "project": "my-project",
     "alive": true, "active": true, "started_at": 1796204400000, "updated_at": 1796204405000}
  ],
  "runs": [ AgentRun, ... ]
}
```

`sessions` 列出 runs 里出现过的会话，以及当前处于 `active` 状态的会话（即使尚未派出任何 run，同样受 `--terminal` / `--session` 过滤）。`alive` 会对同 `(pid, lstart, hc_terminal)` 进程上的旧会话做覆盖判死（仅保留最新 `updated_at` 者）；`active` 表示该会话在所在终端当前活跃（同一终端若存在多个存活会话，仅 `updated_at` 最新者为 `true`）。未入驻 hook 的 `agy` 主控会结合 `presence/<id>.lock` 文件锁合成存活状态。

### 2.2 `AgentRun`（ls 与 show 共用的摘要）

```json
{
  "id": "codex-20261202-153000-12345",     // 外部 run：<kind>-<ts>-<pid>；内置子代理：claude-<id> / codex-sub-<tid> / agy-sub-<cid>
  "kind": "codex",                          // codex | agy | claude（引擎类型）
  "source": "external",                     // external（包装脚本）| subagent（内置子代理）
  "title": "后端：agent-runs CLI",           // Claude 子代理：meta.description；Codex：title/agent_path/nickname；agy：title/简报首行/agent_name
  "subtype": "exec",                        // external：mode；subagent：agentType / agent_role / agent_nickname / agent_name
  "model": "gpt-6.2-astra",                 // 可能为 null
  "effort": "max",                          // 可为 null
  "state": "running",
  "state_reason": null,                     // 人读的一句话，如 "12 分钟无新事件"、"Reconnecting... 3/5"、"退出码 1"
  "session": "34341b8f-...",                // 所属主控会话（Claude / agy / Codex），可为 null
  "terminal": "t2x",                        // 可为 null；跟随所属主控会话当前的 hc_terminal（会话换终端时一起跟过去），
                                            // `codex-run`/`agy-run` 内部派生的子代理继续沿用该外部 run 的会话与终端，
                                            // 没有会话或会话不在登记里的取 run 登记的 hc_terminal
  "background": true,                       // Claude 子代理：meta.requestShape == "background"；其余恒 true
  "started_at": 1796204400000,
  "ended_at": null,
  "last_event_at": 1796204455000,           // 事件文件（及 stderr.log）最新 mtime
  "steps": 14,                              // 能从尾部廉价得到时给出，否则 null
  "current": {"kind": "command", "text": "pytest tests/test_runs.py"},   // 最近一步；无则 null
  "exit_code": null,
  "workdir": "/abs",                        // 外部 agent 的 -C 目录；claude：会话 cwd（无登记时 null）
  "run_dir": "/abs",                        // claude：subagents 目录
  "paths": {"prompt": "/abs/prompt.md", "final": "/abs/final.md", "stderr": "/abs/stderr.log",
            "events": "/abs/events.jsonl"},  // claude：events = agent-<id>.jsonl，其余 null；不存在的文件也给路径
  "resume_cmd": "codex-run -C /abs -r <session> \"...\""   // 无 external_session 时 null；claude 为 null
}
```

`current.kind` / 时间线 `kind` 取值：`command | tool | message | reasoning | error | other`。`current.text` 截到 160 字符，单行（换行换成空格）。

### 2.3 `show --json`

`AgentRun` 全部字段，加上：

```json
{
  "workdir": "/abs", "sandbox": "workspace-write", "mode": "exec",
  "external_session": "...", "review_target": null, "resume_of": null,
  "tokens": {"input": 42000, "output": 3100, "cached": 30000, "reasoning": 900},  // 汇总不到为 null
  "telemetry": {"duration_s": 60.0, "cache_hit_pct": 71.4, "output_tps": 51.7},  // 衍生遥测指标
  "steps": 37,                                       // show 做全量统计
  "timeline": [ Step, ... ],                         // 最近 N 步（--events，缺省 200），时间正序
  "stderr_tail": "...最后 40 行...",                  // 无文件为 ""
  "final_preview": "...final.md 前 64 KiB..."         // 无文件为 null
  "prompt_preview": "...简报前 64 KiB..."            // 外部 agent：prompt.md；Claude：transcript 第一条 user 消息的文本；无则 null
}
```

`telemetry`：`duration_s` 为总耗时秒数（保留 1 位小数）；`cache_hit_pct` 为缓存命中百分比（Codex 的 `input_tokens` 已含 `cached_input_tokens`，按 `cached / input` 计算；Claude 与 `agy` 为分离计数，按 `cached / (input + cached)` 计算；无 token 时为 null）；`output_tps` 在 `duration_s >= 1.0` 且 `output > 0` 时按 `output / duration_s` 估算平均输出速率，否则 null。

`Step`：

```json
{"i": 12, "kind": "command", "text": "pytest -q tests/", "status": "ok",   // running | ok | error
 "duration_s": 3.2, "at": null, "detail": "退出码 0"}                        // at：毫秒，来源无时间则 null；detail 可为 null

步骤时间（只在 `show` 里给）：`at` 是这一步开始的时刻。Claude 取记录自带的 `timestamp`；Codex 和 agy 的事件没有时间，取包装脚本记下的到达时间 `events.times`（每行 `<该行结束处的字节偏移> <毫秒>`，由与 agent 并行的一个 perl 进程每 0.2 s 读一次 events.jsonl 写出，events.jsonl 本身不变；之前的运行没有这个文件，则为 null）。`duration_s`：来源给出的（agy 的 `duration_seconds`）优先；先出现后完成的步骤（命令、工具、agy 的同一 step_index）取两次之间的间隔；只出现一次的步骤（模型输出）取与前一个事件的间隔。Codex/agy 的精度约 0.2 s。
```
`text` 截到 300 字符，可多行；`detail` 截到 300 字符。

### 2.4 各类 agent 的解析

**Codex `events.jsonl`**（每行一个 JSON）
- `thread.started` → external session（结束前也可用来生成 resume_cmd）。
- `item.started` / `item.completed`，按 `item.id` 配对：`command_execution`（text 取 `item.command`，去掉 `/bin/zsh -lc` 一类外壳及引号；completed 时 `exit_code` 非 0 → status error，detail "退出码 N"）、`agent_message`（item.text）、`reasoning`（item.text）、其他 item.type → `other`（text 为类型名）。只有 started 的 → running。
- `error` → kind error，text 为 message；最近一条事件是 `error` 且含 `Reconnecting` → 状态 reconnecting。
- `turn.completed.usage` → 累加 tokens（input_tokens、output_tokens、cached_input_tokens、reasoning_output_tokens）。
- `turn.failed` → error 步骤，并使 state 判为 failed（若进程已结束）。

**agy `events.jsonl`**
- `init` → external session（`conversation_id`）、model。
- `step_update.step_update`：按 `step_index` 归并（后来的覆盖前面的）。kind：`step_type` 为 `agent_response` → message；`user_input` → other（text "收到任务"）；有 `tool_name` → tool，text = `tool_name` + 空格 + `tool_info` 的简短摘要（tool_info 若是对象，取其中第一个字符串值或路径类字段）。`state == "DONE"` → ok，含 `ERROR`/`FAIL` → error，其他 → running。`duration_s` 取 `duration_seconds`。`usage` 累加（input_tokens、output_tokens、thinking_tokens→reasoning、cache_read_tokens→cached）。`steps` = 最大 step_index + 1。
- `result.result.status` 非 `SUCCESS` → failed（进程已结束时）。

**外部 `claude-run` `events.jsonl`**（`claude -p --output-format stream-json --verbose`）
- `system`（`subtype == "init"`）→ `external_session`（`session_id`）、`model`。
- `assistant` / `user` → 与 Claude 子代理相同的 `tool_use` / `tool_result` / `text` 与 `message.usage` 解析；事件无 `timestamp` 时回退到包装脚本记录的 `events.times`。
- `result` → `result_status`（`is_error` 时记错误 `subtype` 或 `"error"`，否则 `subtype` 或 `"success"`）；`is_error` 为真时追加一条 `error` 步骤；非 `success` 时判为 `failed`。

**Claude 子代理**（`<subagents_dir>/agent-<agentId>.jsonl` + `.meta.json`）
- 发现：`sessions/*.json` 里的 `subagents_dir`；另外扫描 `~/.claude/projects/*/*/subagents/*.meta.json`（`$CLAUDE_CONFIG_DIR` 优先于 `~/.claude`），只取 `--since` 窗口内有修改的，这些没有登记会话的子代理 session 可从路径中的目录名得到、terminal 为 null。
- meta：`agentType`→subtype，`description`→title，`model`，`requestShape`→background，`finished: true` → 已结束（**运行中 meta 没有 finished 字段**）。
- transcript 每行一条记录，`timestamp` 为 ISO 时间；`message.content` 中的 `tool_use`（name + input 摘要：Bash 取 `description` 否则 `command`；Read/Edit/Write 取 `file_path`；Grep/Glob 取 `pattern`；其他取第一个字符串参数）→ tool 步骤；对应 `tool_result` 的 `is_error: true` → error；assistant 的 text → message。started_at = 第一条记录时间；at = 记录时间。
- tokens：assistant 记录的 `message.usage` 累加（input_tokens、output_tokens、cache_read_input_tokens→cached）。
- final：`finished` 时为最后一条 assistant text（或 `SubagentHandback` 的 `message`），放进 `final_preview`；`paths.final` 为 null。

**Codex 内置子代理**（`$CODEX_HOME`，缺省 `~/.codex`）
- 发现：以只读查询模式（`PRAGMA query_only = ON`）读取 `state_5.sqlite`（`thread_spawn_edges` + `threads`）与 `thread_history_1.sqlite`（`thread_turns` + `thread_items`）。过滤掉父线程或自身 `originator == "Codex Desktop"` 的记录；交互式终端 Codex（`codex_cli_rs`）与 `codex-run`（`codex_exec`）派出的子代理都会列出。
- 归属：沿 `thread_spawn_edges` 向上追溯，若命中已登记的外部 `codex-run`（按 `external_session` 匹配）则沿用该外部 run 的 `session`、`terminal` 与存活状态；若命中 `_registry/sessions/` 中的 Codex 会话则沿用该会话的终端与进程查活；否则视为未登记会话（交互式终端 Codex 的会话与终端绑定依赖 `~/.codex/hooks.json` 中的 `SessionStart` hook，需在 Codex 首次提示时同意信任后才生效，未同意前子代理仍会归属到该会话但 `terminal` 为 `null`）。
- 状态：按 `thread_turns` 最新一条的 `status` 判定：`completed`→`done`、`failed`→`failed`、`interrupted`→`killed`（原因“已中断”）、`inProgress` 或无 turn→若所属父会话已结束判 `orphaned`，否则按 `last_event_at` 套用 `running`/`quiet`/`stalled`（未登记且超 `stall_after` 判 `orphaned`）。
- 步骤与详情：`ls` 只查步数与最后一条 `thread_items`；`show` 取最近 N 条 `thread_items`（`commandExecution`、`agentMessage`、`reasoning`、`mcpToolCall`、`webSearch`、`fileChange`、`imageView`、`userMessage`、`subAgentActivity`、`collabAgentToolCall` 等），`final_preview` 取 `final_agent_item_id` 或最后一条 `agentMessage`；若 `rollout_path` 存在，尾读 `token_count` 汇总 tokens，必要时首读非加密 `agent_message` 补简报。

**通用自定义 CLI（`GenericLog` 兜底）**
- 任何非内置 `kind` 的外部运行（如通过 `~/.config/agent-runs/runners.json` 调起的自定义 CLI）回退到 `GenericLog`：支持标准 step JSON 行（`{"type":"step","kind":"command|tool|message|reasoning|error|other","text":...,"status":...,"at":...}`），也兼容普通 JSON 或纯文本行（按 `message` 步骤展示）。自定义 `kind` 的 `resume_cmd` 固定为 `null`。

**Gemini（`agy`）内置子代理**（`$ANTIGRAVITY_APP_DATA_DIR`，缺省 `~/.gemini/antigravity-cli`）
- 发现：以只读查询模式读取 `conversation_summaries.db` 中 `parent_conversation_id`（或 `conversation_parents`）非空的记录，配合 `brain/<conversation_id>/.system_generated/logs/transcript.jsonl`。
- 归属：沿父会话链向上追溯，优先匹配外部 `agy-run` 或 `_registry/sessions/` 中的 `agy` 会话；若均未命中，对 `presence/<root_id>.lock` 做非阻塞 `flock` 探测判断父 `agy` 进程是否存活。
- 状态：`killed`→`killed`（“已停止”）；`status == "CASCADE_RUN_STATUS_IDLE"` 且非 `not_fully_idle`→`done`；运行中时若父会话已结束判 `orphaned`，否则套用 `running`/`quiet`/`stalled`。
- transcript 解析：首行 `SYSTEM_MESSAGE` / `USER_INPUT` 提取简报与 `started_at`（截断读取时补读首行以保留标题）；`PLANNER_RESPONSE` 累加 `input_tokens`/`output_tokens`/`cache_read_tokens`，把 `tool_calls` 记为 `tool` 步骤（与后续 `GENERIC` 配对计算耗时和错误状态），其中 `send_message` 的 `Message` 与最终 `content` 作为回复文本（优先取 `send_message` 放进 `final_preview`）。

### 2.5 状态判定（`state`）

外部 agent（登记 state 为 `running` 时，先查活）：
- 查活：对所有登记为 running 的 run，**一次** `ps -o pid=,lstart= -p <pid,...>`；pid 存在且 lstart 与 `wrapper_lstart` 相同才算存活。
- 存活：
  - 最近事件是含 `Reconnecting` 的 `error`：距该事件文件 mtime 超过 `reconnect_stall` → `stalled`（reason "重连超过 N 分钟"），否则 `reconnecting`；
  - 否则按 `now - last_event_at`：`< quiet_after` → `running`；`< stall_after` → `quiet`；否则 `stalled`。
  - 若当前处于 `running` 或 `quiet`，进一步检查最近 12 步中的动作步骤（`command | tool | error`，排除 `Reconnecting` 错误，跳过穿插的 `message`/`reasoning`）：若末尾连续出现 `>= 3` 次规范化文本相同的失败步骤，判为 `stalled`（reason `"连续 N 次重复失败：<摘要>"`）。
- 不存活 → `orphaned`（reason "进程已不在，未登记结束"）。
- 登记为 `done`：`exit_code==0`，且（agy）`result.status` 为 SUCCESS /（外部 claude）为 success、`final.md` 非空 → `done`；final.md 为空 → `failed`（reason "没有最终答复"）。
- 登记为 `failed` → `failed`（reason "退出码 N"）；`killed` → `killed`（reason "收到 SIGTERM" 等）。

内置子代理（Claude / Codex / agy）：
- 正常完成 → `done`；Codex turn 失败 → `failed`；Codex `interrupted` 或 agy `killed` → `killed`。
- 未结束：所属会话（或父外部 run）查活失败 → `orphaned`；否则按最近活动时间套用 running/quiet/stalled（`running`/`quiet` 同样执行上述连续 `>= 3` 次重复失败检测）；**无登记会话且无法确认存活**且超 `stall_after` → `orphaned`。

`state` 全集：`running | reconnecting | quiet | stalled | done | failed | killed | orphaned`。

`state_reason` 用语（界面直接显示，中文）：

| 情形 | state_reason |
|---|---|
| quiet / stalled（无新事件） | `N 分钟无新事件` |
| reconnecting | `第 3/5 次重连`（取 Reconnecting 消息里的 n/m） |
| stalled（重连过久） | `重连超过 N 分钟` |
| stalled（重复失败） | `连续 N 次重复失败：<摘要>` |
| failed（exit≠0） | `退出码 N` |
| failed（无最终答复） | `没有最终答复` |
| failed（agy result 非成功） | `结果状态 <status>` |
| killed | `收到 SIGTERM`（按 signal） |
| orphaned（外部） | `进程异常退出，未正常结束` |
| orphaned（Claude） | `所属会话已结束，子代理未完成` |
| running / done | null |

## 3. Herdr 面板（`herdr/agent-runs/`）

- 只调用 CLI：`exec(<home>/.local/bin/agent-runs, ["ls","--json", ...])`、`show`、`stop`。不直接解析事件文件。
- 刷新：有未结束的 run 时每 2.5 s 一次 `ls`；全部结束时 10 s；另 `watchFolder(_registry)` 触发即刷（runs 与 sessions 都在其下）；刷新进行中再有请求则结束后补一次。窗口不可见时定时和监听都暂停。所有 IO 在 `cx.spawn` 里，`render` 只读内存状态；`checking()` 时不启动任何 IO。
- 范围：默认"本会话"——自动绑定并跟随当前聚焦终端（`focused().terminal`）里处于 `active` 状态的会话；同一终端内切换或恢复其他会话时实时切换，不混入旧会话记录。也可在"全部"视图点击会话分组标题固定查看特定会话，或切回"全部"。
- 列表：顶部状态汇总；按会话分组（分组标题带主控类型 Claude/Gemini/Codex 与终端；右上角 `跳转终端 ↗` 仅在目标会话当前仍 `active` 且对应终端在 Herdr 中存在时才可点击跳转，否则置灰禁用）；未结束的在前；已结束的折叠为"更早 (n)"。支持仅限本面板视图的非破坏性管理（存入 `localStorage` `agent-runs.prefs`，不改底层日志）：置顶（`★`，置顶的已结束项永不折叠）、隐藏（`⊘`，底栏可切换显示/全部恢复）、行内重命名（`✎`）。
- 详情：头部带衍生遥测条（耗时/步数、输入与缓存命中率、输出与估算 `tok/s`、推理 token）；动态（时间线，从旧到新，连续 `>=2` 条已完成的只读/检索工具步折叠为卡片，运行中与报错永不折叠；`reasoning` 思考步可展开/折叠；空文本 `message` 显示 `（无文本输出）`；每步右侧为"开始时刻 · 耗时"，打开或停在底部时跟随最新一步）/ 简报 / 结果 / stderr（仅外部 run 显示）四页；动作：运行中外部 run 提供二次确认的“停止”按钮（`SIGTERM` 超时后显示“强制终止 (KILL)”按钮，传 `--force --timeout 0`）、跳转终端（同样受会话 `active` 与终端存在性门控）、打开目录、复制路径、复制续接命令（仅外部 run 显示）；可展开成整页标签。
- 通知：面板看到某 run 从未结束变为 done/failed/orphaned，或进入 stalled，弹 `notify()`：标题为"<类型><状态>"（如"Codex已完成"），正文一行为"<运行标题> · <状态原因>"（Herdr 通知只显示正文第一行）。不通知：前台内置子代理（主控本来就在等它）、killed（主动停止的）、30 s 内就结束的。首次加载不补发历史通知；多个面板副本之间同一事件只发一次；同一 run 恢复后再次卡住会再提醒。点通知在新标签里钉住该 run。Dock 角标显示当前处于 stalled 的数量（恢复或结束后自动消失）；失败类只用 toast 提示。

## 4. 验收（P1）

自动化（`python3 -m unittest discover -s tests` 全过）：
1. 用假 `codex` / `agy`（PATH 前置的桩脚本，按真实格式逐行吐事件、可 sleep）跑包装脚本：
   - stdout/stderr 原有输出逐字不变（与改动前版本对比，忽略 `run_dir` 中的时间戳/pid 差异）；
   - 运行中 `runs/<id>.json` 为 running 且含 child_pid；结束后为 done/failed、exit_code 正确；
   - 向包装脚本发 TERM：子进程被终止，记录为 killed、signal "TERM"，退出码 143；
   - `--dry-run` 不产生登记；登记目录不可写时仅多一行警告、退出码与无登记时相同；
   - `-T`、审查模式、Markdown 标题、首行四种标题来源。
2. CLI 对 Codex / agy / Claude 子代理三类夹具，`ls --json` 与 `show --json` 字段与 §2 一致；状态判定 §2.5 每个分支至少一个用例（用 `os.utime` 改 mtime 造 quiet/stalled，用不存在的 pid 造 orphaned）。
3. `hook session-start`：stdin 样例 → 写出 sessions 文件，stdout 为空，退出 0；同一 session 再次触发保留 started_at。
4. 性能：2 MiB events.jsonl + 20 条记录，`ls --json` < 200 ms。

人工（我做）：在 Herdr 里真跑 codex-run、agy-run 和一个 Claude 后台子代理，面板 3 s 内反映状态；`kill -9` 包装脚本后 10 s 内显示"异常中断"；Claude 主控仍收到完成通知、`final.md` 正常。

## 5. MCP 服务器（`bin/agent-runs-mcp`）与自定义 CLI 接入

`bin/agent-runs-mcp` 为纯标准库 MCP stdio（JSON-RPC 2.0，自动兼容 NDJSON 与 `Content-Length` 两种分帧）服务端，供任何支持 MCP 的宿主 CLI / IDE 统一发现、启动、查看、等待和停止内置或自定义 CLI agent，并自动纳入 `runs/<id>.json` 登记与 Herdr 面板监控。

- **暴露工具（6 个）**：
  - `list_backends`：列出内置后端（`codex`、`agy`、`claude`）与自定义 runner 及其安装状态；
  - `run_agent`：启动内置包装脚本或自定义 runner（支持前台等待或 `background=true` 异步返回 `run_id`，`stdin/stdout` 与 MCP 管道完全隔离）；
  - `list_runs`：查询被监控的运行列表与活跃会话（支持 `terminal`/`session`/`since`/`all`/`state="live"`/`backend`/`limit` 过滤）；
  - `get_run`：查看单个 `run_id` 的状态、遥测、token、时间线、简报、输出与 stderr；
  - `wait_run`：等待单个或多个 `run_id` 结束（`mode: "all" | "any"`，`stop_on_stalled` 缺省 `true`）；
  - `stop_run`：调用 `agent-runs stop` 安全终止运行中的外部 agent（支持 `force`、`timeout_s`）。
- **自定义 CLI Runner（`$AGENT_RUNS_RUNNERS` 或 `~/.config/agent-runs/runners.json`）**：
  - 顶层 JSON 对象按 `<name>` 定义自定义 CLI（不可覆盖 `codex`/`agy`/`claude`）：含 `command`（字符串数组，禁用 shell 拼接）、可选 `description`、`check_bin`、`mode`、`model_flag` / `effort_flag` / `mode_flag` / `resume_flag`（逐元素替换 `{prompt}`、`{prompt_file}`、`{workdir}`、`{model}`、`{effort}`、`{mode}`、`{resume}`、`{out_dir}`）与 `env`。
  - 启动时通过 `agent-runs-mcp --exec-runner SPEC.json` 执行，按 schema 1 登记 `wrapper_pid` / `wrapper_lstart` / `child_pid` 与 `AGENT_RUNS_EXTERNAL=1`，将 `stdout` 逐行写入 `final.md` 与 `events.jsonl`（供 `GenericLog` 解析），并完整支持信号转发与 `agent-runs stop`。
- **安装接入（`./install.sh --mcp`）**：默认 `./install.sh` 仅软链 `agent-runs-mcp` 到 `~/.local/bin/`；显式传 `--mcp` 时分别向 `~/.gemini/config/mcp_config.json`、`~/.claude.json`、`~/.codex/config.toml` 注册 `agent-runs` stdio 服务（`--uninstall` 一并清理）。
