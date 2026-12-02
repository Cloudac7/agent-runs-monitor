# agent-runs-monitor 规格（v1：P1 数据层 + P2 Herdr 面板）

目标：在 Herdr 右侧面板里看到 Claude Code 派出去的三类 agent 的实时情况：
Claude 内置子代理（Agent 工具）、Codex（`codex-run`）、Gemini（`agy-run`）。

## 0. 组成与边界

| 部分 | 路径 | 说明 |
|---|---|---|
| 包装脚本 | `scripts/codex-run`、`scripts/agy-run` | 现有脚本，增加运行登记、`-T` 标题、信号处理 |
| 登记助手 | `scripts/agent-run-registry.sh` | 两个包装脚本 `source` 的共用函数 |
| CLI | `bin/agent-runs` | Python 3.9+，只用标准库；单文件 |
| 测试 | `tests/` | `python3 -m unittest discover -s tests`；不依赖 pytest |
| Herdr mod | `herdr/agent-runs/` | `mod.json` + `main.js`（gpui-kit），只通过 CLI 取数据 |
| 安装 | `install.sh` | 软链到 `~/.claude/scripts/`、`~/.local/bin/`、`~/.config/herdr-app/mods/`；登记 Claude Code hook（SessionStart、SubagentStart、SubagentStop） |

不变量：
- 包装脚本已有的参数、stderr 启动行、stdout 结束输出、`final.md`/`session.txt`/`events.jsonl` 的内容与格式**完全不变**。Claude 主控依赖它们。
- 登记失败（磁盘、权限、jq 出错）只向 stderr 打一行 `agent-runs: registry ...` 警告，不影响 agent 运行和退出码。这是本工具唯一的容错要求。
- `--dry-run` 不登记。

## 1. 登记目录

根目录：`$AGENT_RUNS_REGISTRY`，缺省 `~/.cache/agent-runs/_registry`（与 `AGENT_RUNS_DIR`、`-o` 无关）。

```
_registry/
  runs/<run_id>.json          外部 agent，每次运行一个
  sessions/<session_id>.json  Claude 会话，SessionStart hook 写
  claude.ping                 SubagentStart/SubagentStop hook 触碰，只为唤醒面板的目录监听
```

所有写入都是"写同目录临时文件 → mv"，原子替换。时间一律为 epoch 毫秒（整数）。

### 1.1 `runs/<run_id>.json`

`run_id` = run_dir 的 basename 不可靠（`-o` 常给 `.../codex`），改为 `<kind>-<YYYYmmdd-HHMMSS>-<wrapper_pid>`。

```json
{
  "schema": 1,
  "run_id": "codex-20261202-153000-12345",
  "kind": "codex",                      // codex | agy
  "mode": "exec",                       // codex: exec | review | resume；agy: auto | accept-edits | plan
  "title": "后端：agent-runs CLI",
  "state": "running",                   // running | done | failed | killed
  "model": "gpt-6.2-astra",
  "effort": "max",
  "sandbox": "workspace-write",         // codex 的沙箱；agy 为 null
  "workdir": "/abs/path",
  "run_dir": "/abs/path",
  "review_target": null,                // codex --review 的目标，否则 null
  "resume_of": null,                    // -r 的值，否则 null
  "wrapper_pid": 12345,
  "wrapper_lstart": "Wed Dec  2 15:30:00 2026",   // ps -o lstart= -p $$ 原样
  "pgid": 12340,
  "child_pid": 12350,                   // codex/agy 进程；启动后回填
  "started_at": 1796204400000,
  "ended_at": null,
  "exit_code": null,
  "signal": null,                       // "TERM" | "INT" | "HUP" | null
  "final_bytes": null,                  // 结束时 final.md 的字节数（运行目录可能被后续运行复用）
  "result_status": null,                // agy 结束时 result 事件的 status；codex 为 null
  "external_session": null,             // 结束时从 session.txt 回填
  "claude_session": "34341b8f-...",     // $CLAUDE_CODE_SESSION_ID 或 null
  "claude_pid": 60478,                  // $CLAUDE_PID 或 null
  "hc_terminal": "t2x"                  // $HC_TERMINAL_ID 或 null
}
```

状态写入时机：
- 启动：在 prompt.md 写好、命令即将执行时写 `state=running`（此时 child_pid 可为 null），子进程起来后立即回填 `child_pid`。
- 正常结束：`exit_code==0` → `done`，否则 `failed`；回填 `ended_at`、`exit_code`、`external_session`。
- 收到 TERM/INT/HUP：把信号转发给子进程，等它退出，写 `killed`、`signal`、`ended_at`，以 128+信号号退出。
  为此子进程改为后台启动 + `wait`（bash 在前台子进程运行时会推迟 trap）；stdin 仍是 `/dev/null`，重定向不变。
- SIGKILL 无法登记，由 CLI 推断为 `orphaned`（见 3.2）。

### 1.2 `-T TITLE`（两个脚本都加）

标题缺省规则，依次取第一个非空者，截到 60 个字符：
1. `-T` 的值；
2. 审查模式：`审查 <target>`（如 `审查 main`、`审查 uncommitted`）；
3. 提示正文（命令行 + `-f` 文件，不含 preamble）里第一个 Markdown 标题行（`#` 开头，去掉 `#` 和空白）；
4. 提示正文的第一个非空行。

`usage()` 里加上 `-T` 的说明。

### 1.3 `sessions/<session_id>.json`

由 `agent-runs hook session-start` 写入（Claude Code SessionStart 命令 hook，stdin 为 hook JSON：`session_id`、`transcript_path`、`cwd`、`source` 等）。

hook 装好之前就在运行的会话没有这个文件。CLI 另读 Claude Code 自己的运行中会话登记 `~/.claude/sessions/<pid>.json`（`pid`、`sessionId`、`cwd`、`startedAt`、`procStart`），补上本目录里没有的会话：终端取该进程环境里的 `HC_TERMINAL_ID`（`ps -wwE`），`procStart` 是 UTC，换成本地时间后与 `ps` 的 lstart 比对判断存活。全局扫描到的 `subagents/` 目录按目录上一级的会话 id 对应到会话。

```json
{
  "schema": 1,
  "session_id": "34341b8f-...",
  "transcript_path": "/Users/x/.claude/projects/<proj>/<sid>.jsonl",
  "subagents_dir": "/Users/x/.claude/projects/<proj>/<sid>/subagents",
  "cwd": "/abs/path",
  "source": "startup",                 // startup | resume | clear | compact
  "claude_pid": 60478,                 // $CLAUDE_PID；没有则用 hook 进程的父进程 pid
  "claude_lstart": "Wed Dec  2 ...",   // 该 pid 的 ps lstart
  "hc_terminal": "t2x",                // $HC_TERMINAL_ID 或 null
  "started_at": 1796204400000,         // 首次写入时间；同一 session 再次触发时保留
  "updated_at": 1796204400000
}
```

hook 永远退出 0、不向 stdout 输出（stdout 会进 Claude 上下文）。

## 2. CLI：`agent-runs`

```
agent-runs ls   [--json] [--terminal T] [--session SID] [--since DUR | --all]
                [--quiet-after S] [--stall-after S] [--reconnect-stall S]
agent-runs show <id> [--json] [--events N]
agent-runs hook session-start          # 读 stdin
agent-runs hook ping                   # 读掉 stdin，触碰 _registry/claude.ping
```

- `--since` 缺省 `24h`（支持 `30m`、`24h`、`7d`），按 `max(started_at, last_event_at)` 过滤；**未结束的永远列出**。`--all` 不过滤。
- `--terminal T`：只列所在终端为 T 的 run（见下文 `terminal`），Claude 子代理和外部 run 同一口径。
- 阈值缺省：`--quiet-after 180`、`--stall-after 600`、`--reconnect-stall 180`（秒）。
- 无 `--json` 时打印人读的表格（宽度随意，供 Claude 主控和人在终端里看）。
- `show` 的 id 不存在：stderr 报错，退出码 3。
- 排序：未结束的在前（按 started_at 升序），已结束的在后（按 ended_at 降序）。
- 性能：`ls` 每个事件文件只从尾部读（≤256 KiB）；尾部没有会话 id 时另读首行（≤64 KiB）；20 条记录、单个 events.jsonl 2 MiB 时 `ls --json` < 200 ms（本机）。

### 2.1 `ls --json` 输出

```json
{
  "now": 1796204460000,
  "thresholds": {"quiet_after": 180, "stall_after": 600, "reconnect_stall": 180},
  "sessions": [
    {"session_id": "...", "hc_terminal": "t2x", "cwd": "/abs", "project": "my-project",
     "alive": true, "started_at": 1796204400000}
  ],
  "runs": [ AgentRun, ... ]
}
```

`sessions` 列出 runs 里出现过的会话（有登记的），供界面分组和显示会话名。

### 2.2 `AgentRun`（ls 与 show 共用的摘要）

```json
{
  "id": "codex-20261202-153000-12345",     // Claude 子代理：claude-<agentId>
  "kind": "codex",                          // codex | agy | claude
  "title": "后端：agent-runs CLI",           // Claude：meta.description
  "subtype": "exec",                        // codex/agy：mode；claude：agentType（如 Explore）
  "model": "gpt-6.2-astra",                 // claude：meta.model，可能为 null
  "effort": "max",                          // 可为 null
  "state": "running",
  "state_reason": null,                     // 人读的一句话，如 "12 分钟无新事件"、"Reconnecting... 3/5"、"exit 1"
  "session": "34341b8f-...",                // 所属 Claude 会话，可为 null
  "terminal": "t2x",                        // 可为 null；跟随会话：有所属会话的取该会话当前的 hc_terminal
                                            // （会话换了终端，如 Herdr 重启后续接，run 一起跟过去），
                                            // 没有会话或会话不在登记里的取 run 登记的 hc_terminal
  "background": true,                       // claude：meta.requestShape == "background"；外部 agent 恒 true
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
  "steps": 37,                                       // show 做全量统计
  "timeline": [ Step, ... ],                         // 最近 N 步（--events，缺省 200），时间正序
  "stderr_tail": "...最后 40 行...",                  // 无文件为 ""
  "final_preview": "...final.md 前 64 KiB..."         // 无文件为 null
  "prompt_preview": "...简报前 64 KiB..."            // 外部 agent：prompt.md；Claude：transcript 第一条 user 消息的文本；无则 null
}
```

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

**Claude 子代理**（`<subagents_dir>/agent-<agentId>.jsonl` + `.meta.json`）
- 发现：`sessions/*.json` 里的 `subagents_dir`；另外扫描 `~/.claude/projects/*/*/subagents/*.meta.json`（`$CLAUDE_CONFIG_DIR` 优先于 `~/.claude`），只取 `--since` 窗口内有修改的，这些没有登记会话的子代理 session/terminal 为 null（session 可从路径中的目录名得到，terminal 为 null）。
- meta：`agentType`→subtype，`description`→title，`model`，`requestShape`→background，`finished: true` → 已结束（**运行中 meta 没有 finished 字段**）。
- transcript 每行一条记录，`timestamp` 为 ISO 时间；`message.content` 中的 `tool_use`（name + input 摘要：Bash 取 `description` 否则 `command`；Read/Edit/Write 取 `file_path`；Grep/Glob 取 `pattern`；其他取第一个字符串参数）→ tool 步骤；对应 `tool_result` 的 `is_error: true` → error；assistant 的 text → message。started_at = 第一条记录时间；at = 记录时间。
- tokens：assistant 记录的 `message.usage` 累加（input_tokens、output_tokens、cache_read_input_tokens→cached）。
- final：`finished` 时为最后一条 assistant text（放进 `final_preview`）；`paths.final` 为 null。

### 2.5 状态判定（`state`）

外部 agent（登记 state 为 `running` 时，先查活）：
- 查活：对所有登记为 running 的 run，**一次** `ps -o pid=,lstart= -p <pid,...>`；pid 存在且 lstart 与 `wrapper_lstart` 相同才算存活。
- 存活：
  - 最近事件是含 `Reconnecting` 的 `error`：距该事件文件 mtime 超过 `reconnect_stall` → `stalled`（reason "重连超过 N 分钟"），否则 `reconnecting`；
  - 否则按 `now - last_event_at`：`< quiet_after` → `running`；`< stall_after` → `quiet`；否则 `stalled`。
- 不存活 → `orphaned`（reason "进程已不在，未登记结束"）。
- 登记为 `done`：`exit_code==0`，且（agy）`result.status` 为 SUCCESS、`final.md` 非空 → `done`；final.md 为空 → `failed`（reason "无最终答复"）。
- 登记为 `failed` → `failed`（reason "exit N"）；`killed` → `killed`（reason "收到 SIGTERM" 等）。

Claude 子代理：
- `finished: true` → `done`。
- 未结束：所属会话有登记且 `claude_pid`+`claude_lstart` 查活失败 → `orphaned`；否则按 transcript mtime 套用 running/quiet/stalled；**无登记会话**且 mtime 超过 `stall_after` → `orphaned`。

`state` 全集：`running | reconnecting | quiet | stalled | done | failed | killed | orphaned`。

`state_reason` 用语（界面直接显示，中文）：

| 情形 | state_reason |
|---|---|
| quiet / stalled（无新事件） | `N 分钟无新事件` |
| reconnecting | `第 3/5 次重连`（取 Reconnecting 消息里的 n/m） |
| stalled（重连过久） | `重连超过 N 分钟` |
| failed（exit≠0） | `退出码 N` |
| failed（无最终答复） | `没有最终答复` |
| failed（agy result 非成功） | `结果状态 <status>` |
| killed | `收到 SIGTERM`（按 signal） |
| orphaned（外部） | `进程异常退出，未正常结束` |
| orphaned（Claude） | `所属会话已结束，子代理未完成` |
| running / done | null |

## 3. Herdr 面板（`herdr/agent-runs/`）

- 只调用 CLI：`exec(<home>/.local/bin/agent-runs, ["ls","--json", ...])`、`show`。不直接解析事件文件。
- 刷新：有未结束的 run 时每 2.5 s 一次 `ls`；全部结束时 10 s；另 `watchFolder(_registry)` 触发即刷（runs 与 sessions 都在其下）；刷新进行中再有请求则结束后补一次。窗口不可见时定时和监听都暂停。所有 IO 在 `cx.spawn` 里，`render` 只读内存状态；`checking()` 时不启动任何 IO。
- 范围：默认"本终端"——聚焦终端的 `HC` 地址（`focused().terminal`）；聚焦不在终端上时保留上一个。可切"全部"。
- 列表：顶部状态汇总；按会话分组；未结束的在前；已结束的折叠为"更早 (n)"。
- 详情：动态（时间线，从旧到新，每步右侧为"开始时刻 · 耗时"；打开或停在底部时跟随最新一步）/ 简报 / 结果 / stderr 四页；动作：跳转主控终端、打开目录、复制路径、复制续接命令；可展开成整页标签。
- 通知：面板看到某 run 从未结束变为 done/failed/orphaned，或进入 stalled，弹 `notify()`：标题为"<类型><状态>"（如"Codex已完成"），正文一行为"<运行标题> · <状态原因>"（Herdr 通知只显示正文第一行）。不通知：前台 Claude 子代理（主控本来就在等它）、killed（主动停止的）、30 s 内就结束的。首次加载不补发历史通知；多个面板副本之间同一事件只发一次；同一 run 恢复后再次卡住会再提醒。点通知在新标签里钉住该 run。Dock 角标显示当前处于 stalled 的数量（恢复或结束后自动消失）；失败类只用 toast 提示。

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
