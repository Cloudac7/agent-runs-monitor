# agent-runs-monitor 规格（v1.1：P1 数据层 + P2/P3 Herdr 面板）

目标：在 Herdr 右侧面板里看到 Claude Code、Gemini（`agy`）、Codex CLI 三类主控会话派出的所有 agent 的实时情况：
包括三端各自的内置子代理，以及通过包装脚本调起的外部 agent（`codex-run`、`agy-run`、`claude-run`，以及按声明调起其他 CLI 的 `agent-run`）。

## 0. 组成与边界

| 部分 | 路径 | 说明 |
|---|---|---|
| 包装脚本 | `scripts/codex-run`、`scripts/agy-run`、`scripts/claude-run` | 非交互调起 Codex / agy / Claude CLI，统一运行登记、`-T` 标题、信号处理 |
| 通用包装脚本 | `scripts/agent-run`、`scripts/runners.json` | 按 runners.json 的声明调起其他 CLI（内置 opencode），登记与输出同上（见 1.4） |
| 登记助手 | `scripts/agent-run-registry.sh` | 各包装脚本 `source` 的共用函数 |
| CLI | `bin/agent-runs` | Python 3.9+，只用标准库；单文件 |
| 测试 | `tests/` | `python3 -m unittest discover -s tests`；不依赖 pytest |
| Herdr mod | `mods/agent-runs/` | `mod.json` + `main.js`（gpui-kit），只通过 CLI 取数据 |
| 安装 | `install.sh` | 软链包装脚本与 CLI 到 `~/.local/bin/`（并保留 `~/.claude/scripts/` 软链），复制 mod 到 `~/.config/herdr-app/mods/`，登记三端 hook |

不变量：
- 包装脚本已有的参数、stderr 启动行、stdout 结束输出、`final.md`/`session.txt`/`events.jsonl` 的内容与格式**完全不变**。Claude 主控依赖它们。
- 登记失败（磁盘、权限、jq 出错）只向 stderr 打一行 `agent-runs: registry ...` 警告，不影响 agent 运行和退出码。这是本工具唯一的容错要求。
- `--dry-run` 不登记。
- 取值的选项缺了值（如命令行以 `-m` 结尾）时报 `<脚本>: <选项> 缺少取值`，退出码 2（此前会卡在参数循环里）。
- `-f` 的提示文件（或标准输入）读不了时报 `<脚本>: 读不了提示文件 …`，退出码 2，不登记也不启动：简报里常写着范围与约束，不能只带着命令行上的片段开跑。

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
  "kind": "codex",                      // codex | agy | claude | agent-run 的 runner 名（如 opencode）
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

`agent-run` 的记录另有几项（由包装脚本经 `REGISTRY_EXTRA` 并入，`failure` 在结束时写入）：`"parser"`（`claude | opencode | text`，CLI 据此解析 events.jsonl）、`"resumable"`（runner 声明了 `resume` 时为 true，CLI 据此给出 `resume_cmd`）、`"terminal_resume"`（runner 声明的终端交互续接命令模板数组，未声明时为 `null`，CLI 据此给出 `terminal_resume_cmd`），以及解析出错误时的 `"failure"`（如 opencode 的 error 事件；列表的尾读可能看不到它，运行目录也可能被复用，所以记进登记，已结束的 run 据此判 failed）；`mode` 为所用的 `--mode` 取值（未声明 modes 时为 `"default"`）。没有 `parser` 的记录，`kind` 为 codex/agy/claude 的按各自的解析器；其他 `kind`（早先版本的自定义 runner，名字也可能就叫 opencode）按兼容的结构化读法：`{"type":"step","kind":…,"text":…,"status":…}` 行照旧成为步骤，其余行按文本。

状态写入时机：
- 启动：在 prompt.md 写好、命令即将执行时写 `state=running`（此时 child_pid 可为 null），子进程起来后立即回填 `child_pid`。
- 正常结束：`exit_code==0` → `done`，否则 `failed`；回填 `ended_at`、`exit_code`、`external_session`。
- 收到 TERM/INT/HUP：把信号转发给子进程，等它退出，写 `killed`、`signal`、`ended_at`，以 128+信号号退出。
  为此子进程改为后台启动 + `wait`（bash 在前台子进程运行时会推迟 trap）；stdin 仍是 `/dev/null`（声明 `"prompt": "stdin"` 的 runner 改为 prompt.md），重定向不变。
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
- **Gemini（`agy`）**（`~/.gemini/config/hooks.json`）：`agent-runs hook agy-session-start`（stdin 为 camelCase JSON：`conversationId`、`cwd`、`workspacePaths`、`transcriptPath`；stdout 必须输出 `{}`）。agy 只在新对话的第一条提示时触发它，续接已有对话时不触发（见下文 `sessions` 的 `alive`）。另登记 `PostToolUse`（`matcher: "invoke_subagent|swarm"`）调用 `agent-runs hook agy-ping`（触碰 `agy.ping` 并输出 `{}`）。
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
  "parent_session": "71e573df-...",    // 仅 claude，source 为 clear 或 fork（/branch）时：同一进程此前所在的会话
  "parent_via": "clear",               // clear | fork；没有来历时两项都不写
  "started_at": 1796204400000,         // 首次写入时间；同一 session 再次触发时保留
  "updated_at": 1796204400000
}
```

会话来历（`parent_session` / `parent_via`）：Claude Code 的 /clear 与 /branch 都在同一进程里换成新会话 ID，并以 `source` 为 `clear` / `fork` 触发 `SessionStart`（2.1.335 实测）。进程每次换会话（启动、恢复、/clear、/branch、压缩）都会触发 `SessionStart`，hook 每次把"该进程现在所在的会话"记进 `processes/<pid>.json`（`{"pid","lstart","session_id"}`）；/clear、/branch 时先读它，`pid` 与 `lstart` 都相符就以其中的会话为来历，所以 `/resume` 回到旧会话后再 /clear，来历是那个旧会话，也不受别的进程改写该会话登记的影响。进程在 hook 记它之前就已启动时，由 `ls` 补记：对没有这个文件（或 `lstart` 不符）的运行中 Claude 进程，按 Claude Code 自己的 `~/.claude/sessions/<pid>.json` 写一次（面板每几秒列一次，升级后很快就补上）。仍不知道时不记来历，不按时间先后猜：猜错会把别的会话的运行显示成这段的历史。`startup` 与 `resume` 不记来历（换到的是另一段对话）；在新进程里 `claude --resume <id> --fork-session` 没有同进程的前一会话，也不记。之后同一会话再触发（压缩、恢复）重写记录时保留已有的来历。

hook 永远退出 0；Claude / Codex hook 不向 stdout 输出，`agy-*` hook 始终向 stdout 输出 `{}`。三个包装脚本运行外部 agent 时设置 `AGENT_RUNS_EXTERNAL=1`，使 `SessionStart` hook 跳过向 `sessions/` 写入非交互外部会话记录，避免污染主控会话登记。

`codex-run` 在 `NO_PROXY` 与 `no_proxy` 都为空时把两者设为 `*`，让 Codex 自身直连：Claude Code 会把自己的 `HTTP(S)_PROXY`（用户的网络中继）传给它启动的命令，Codex 的 Responses WebSocket 经这个中继连不上（`failed to connect to Responses WebSocket`）。Codex 执行的命令不受影响：用户的 `~/.codex/config.toml` 里 `shell_environment_policy.inherit = "core"`，不传代理变量，`set` 又另设了 `HTTP(S)_PROXY` 与空的 `NO_PROXY`。若改成 `inherit = "all"`（Codex 的默认），须在 `set` 里写明 `NO_PROXY` 与 `no_proxy` 两种写法（curl 等优先读小写），否则命令会继承这里的 `*`。要让 Codex 走代理，给 `NO_PROXY` 一个非空值（如 `localhost`）。

### 1.4 `agent-run` 与 `runners.json`

`agent-run RUNNER [选项] [PROMPT...]` 按声明调起任意非交互 CLI；`agent-run --list` 列出声明及是否已安装。选项与其他包装脚本一致（`-C`、`-m`、`-e`、`--mode`、`-r ID|last`、`-o`、`-T`、`-f`、`--no-preamble`、`--dry-run`），另有 `-a ARG`（原样追加给该 CLI，可重复）。runner 没有声明的选项直接拒绝（退出码 2），不登记。`--list` 判断是否已安装时与启动前一样带着声明的 `env` 查找；写坏的单条声明只显示为未安装，文件本身不是对象时退出码 2。产物、stderr 启动行（`agent-run: runner=… model=… mode=… workdir=… run_dir=…`）与 stdout 结束输出（`== agent-run <runner> finished ==`、`exit:`、`run_dir:`、`session:`（可续接时附续接命令）、`final.md` 全文；没有最终答复时先列解析出的错误（如 opencode 的 error 事件，它不写 stderr），再列 stderr.log 末尾）同其他包装脚本。

声明来自两处，同名时整条以后者为准：脚本旁的 `runners.json`（内置），`$AGENT_RUNS_RUNNERS` 或 `~/.config/agent-runs/runners.json`（用户）。runner 名只能含字母、数字、`-`、`_`，且不能是 `codex`、`agy`、`claude`（它们有专用脚本）。

```json
{
  "opencode": {
    "description": "OpenCode（opencode run）",                      // --list 里显示
    "command": ["opencode", "run", "--format", "json", "--standalone"], // 必填：可执行文件与固定参数
    "prompt": "stdin",             // 提示在命令行上的写法，{} 换成提示全文；"stdin" 表示从标准输入给；缺省 ["{}"]。
                                   // opencode 从标准输入读：放在命令行上时，以 - 开头的提示会被当成选项，
                                   // 而在提示前加 "--" 又会让它把提示收两遍（opencode 2.2.5 实测）
    "model": ["-m", "{}"],         // -m 的写法；未声明则拒绝 -m
    "effort_in_model": "#",        // 强度不是单独的参数，而是用这个分隔符接在模型名后（provider/model#high）
    "effort": null,                // -e 的写法；未声明（也没有 effort_in_model）则拒绝 -e；两者不能同时声明
    "modes": {"default": [], "auto": ["--auto"], "plan": ["--agent", "plan"]},  // --mode 的取值与参数（每项都须是字符串数组）
    "default_mode": "default",     // 不给 --mode 时所用
    "resume": ["-s", "{}"],        // -r ID；未声明则不可续接
    "resume_last": ["-c"],         // -r last
    "terminal_resume": ["opencode", "-s", "{}"],  // 可选：在终端交互续接的完整命令行模板（非空字符串数组，须有一项含 {}，{} 换成会话 id）
    "env": {},                     // 额外环境变量
    "parser": "opencode",          // claude（stream-json）| opencode | text；缺省 text
    "session_db_command": ["opencode", "debug", "paths"]  // 可选：输出中 "db <路径>" 一行是该 CLI 的会话库；
                                   // 只对声明了它的 runner 运行（parser 只说明输出格式，command 可能是转发参数的脚本，
                                   // 会把它当成任务去跑）
  }
}
```

声明了 `effort_in_model` 时，`-e high` 须与 `-m` 一起给，拼成 `-m provider/model#high`；`-m` 已带分隔符时不能再给 `-e`，`-e` 本身也不能含分隔符（`-e '#high'` 会拼出 `##`）。登记的 `model`、`effort` 是拆开的两项：`-m provider/model#high` 与 `-m provider/model -e high` 都记作 `provider/model` 与 `high`。

命令行按 `command` + `model` + `effort` + 所选 mode + `resume`/`resume_last` + `-a` 的参数 + `prompt` 拼出。启动前在 `-C` 目录、带着声明的 `env` 查找 `command[0]`（`env` 可改 `PATH`，命令也可以是 `./tool`），找不到时退出码 127。`--dry-run` 与续接提示里的路径、会话 id 按 shell 转义；提示从标准输入给时，`--dry-run` 在命令后显示 `< prompt.md` 的重定向。结束后包装脚本调用 `agent-runs digest <parser> events.jsonl` 取会话 id、最终答复（写入 final.md）、结果状态和错误，与列表用同一套解析；CLI 知道 run 实际所用的模型与强度时（opencode，见 2.4），也一并取回，写进登记的 `model`、`effort`，并记 `"model_actual": true`。

内置的 opencode 用 `--standalone`：私有服务进程是包装脚本的后代，停止时随之结束（默认的后台服务不是）。非交互运行时 opencode 会自动拒绝需要询问的权限：`default` 按用户配置，`auto` 批准未明确拒绝的权限，`plan` 用只读的 plan agent。

## 2. CLI：`agent-runs`

```
agent-runs ls   [--json] [--terminal T] [--session SID] [--since DUR | --all]
                [--quiet-after S] [--stall-after S] [--reconnect-stall S]
agent-runs show <id> [--json] [--events N]
agent-runs stop <id> [--force] [--timeout S] [--json]
agent-runs digest <claude|opencode|text> <events.jsonl> [--session-db PATH] [--since MS]   # agent-run 用：{"session","final","status","error","model","effort"}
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
- `show` 的 id 不存在：stderr 报错，退出码 3；同时有来源读不了（`warnings` 非空，这条 run 可能就在其中）时退出码 1，stderr 先列出读取失败的原因。
- `stop <id>`：只停止登记在 `runs/<id>.json` 中的外部 run。先用 `ps` 核验 `wrapper_pid` 与 `wrapper_lstart`，防 PID 复用误杀。默认发送 `SIGTERM` 并等待最多 `--timeout` 秒（缺省 5）；退出返回 0，超时未退出返回 1（`已发送 SIGTERM，进程仍在退出中`）。带 `--force` 时，若 `--timeout 0` 直接升级，否则等待超时后先冻结再强杀：取 `ps -axo pid,ppid,lstart` 快照，复核包装脚本的 `lstart`，自上而下对包装脚本及其全部后代进程（agent、agent 自己起的进程、打时间戳的旁路进程）发 `SIGSTOP`，再取快照，冻结新出现的后代，直到没有新进程；停住的进程既不能派生也不会自行退出（其死去的子进程留作僵尸，PID 不会被复用），所以随后发的 `SIGKILL` 正好落在冻结的这些进程上；`SIGKILL` 先子后父，包装脚本最后（它一退出，停住的进程组即成孤儿，内核会给组内成员发 `SIGHUP` 与 `SIGCONT`）。冻结后发现包装脚本的 `lstart` 变了（PID 已被复用）则发 `SIGCONT` 恢复并放弃。冻结到强杀期间 CLI 暂缓处理 INT/TERM/HUP，以免中途退出留下一棵停住的进程树。调用者自己就在这棵树里（agent 的命令在停自己的 run）时，在发任何信号前拒绝，退出码 1。无权发信号的后代（如他人 UID 的进程）跳过，其余照常终止，退出码 1，消息列出仍在运行的 PID（面板把它显示为错误）。最后原子回填 `state=killed`、`signal=KILL`、`exit_code=137`。已结束或进程已不在的 run 幂等返回 0（`stopped: false`）；内置子代理拒绝停止并返回退出码 2；找不到 id 返回退出码 3。
- 排序：未结束的在前（按 started_at 升序），已结束的在后（按 ended_at 降序）。
- 性能：`ls` 每个事件文件只从尾部读（256 KiB 起）；尾部没有会话 id 时另读首行（≤64 KiB）；尾部里只解析到足以得出最近 12 步（连同它们的结果）为止。为使 `ls` 的状态（含重复失败判定和次数）与读全文件的 `show` 一致，尚未结束的 run 在尾部还定不下时往前多读（每次 ×4，最多 4 MiB）：尾部里一步都没有（最新一步就比尾部大），或不足 12 步且末尾那串相同失败一直延续到尾部开头。尾部里只有模型输出（没有命令、工具、错误步骤）时不往前读：流式长回复会让每次列表都读几 MiB；此时若之前恰有连续失败，`ls` 判为 running 而 `show` 判为 stalled。20 条记录、单个 events.jsonl 2 MiB 时 `ls --json` < 200 ms（本机）。

### 2.1 `ls --json` 输出

```json
{
  "now": 1796204460000,
  "thresholds": {"quiet_after": 180, "stall_after": 600, "reconnect_stall": 180},
  "sessions": [
    {"session_id": "...", "host": "claude", "hc_terminal": "t2x", "cwd": "/abs", "project": "my-project",
     "alive": true, "active": true, "started_at": 1796204400000, "updated_at": 1796204405000,
     "lineage": [{"session_id": "...", "via": "clear", "until": 1796204400000,
                  "terminal_resume_cmd": "cd /abs && claude --resume ..."}],
     "terminal_resume_cmd": "cd /abs && claude --resume ..."}
  ],
  "runs": [ AgentRun, ... ],
  "warnings": []                       // 读不了的来源，如 "Codex 子代理读取失败：no such table: ..."
}
```

`warnings`：Codex / agy 的子代理来自它们自己的 sqlite 库，库的结构会随上游升级变（文件名带版本号）。某个来源读失败（sqlite 错误、记录形状不符，或其目录进不去等 OSError；探测库文件是否存在时只把“不存在”当作没有这个来源，进不去的目录照样报错）时只丢掉这一来源的 run，在这里记一句，其余照常列出；文本模式与 `show` 找不到时把它打到 stderr。面板把它显示在顶部汇总条下方。

`sessions` 列出 runs 里出现过的会话，以及当前处于 `active` 状态的会话（即使尚未派出任何 run，同样受 `--terminal` / `--session` 过滤）。`lineage`：该会话经 /clear、/branch 而来的更早会话，由近到远，沿登记里的 `parent_session` 追溯（遇到环、追到未登记的会话或满 32 段即止；没有来历为 `[]`）；`via` 是下一段由它而来的方式（`clear` | `fork`），`until` 是下一段开始的时刻：此前启动的运行才算这段的历史（/branch 后原会话仍可回去继续派活，那些运行不属于分支）。`alive` 会对同 `(pid, lstart, hc_terminal)` 进程上的旧会话做覆盖判死：只保留该进程当前所在的会话。当前会话以 Claude Code 自己的 `~/.claude/sessions/<pid>.json` 为准（`sessionId`，`procStart` 须与进程启动时刻相符；/clear、/branch 后立即改写，2.1.335 实测），读不到时取 `updated_at` 最新者。登记里某会话记的进程已退出，而这个文件说某个运行中的进程正在该会话里（hook 漏记了一次恢复），以文件为准改记到该进程，终端取该进程自己的 `HC_TERMINAL_ID`，没有则为空（不沿用旧进程的窗格）。`agy` 续接对话（`--conversation`、`-r`、`--resume`，1.5.27 实测）不触发 `SessionStart`，登记仍记着最初启动该对话的进程；对话开着时，所在的 agy 进程对 `presence/<id>.lock` 持有 `flock`。登记的进程已退出而这把锁被持有时，改记到打开着这个锁文件的 agy 进程（`ps` 按进程名找出 agy 进程，再用 `lsof -p` 查锁文件；只在这种情况下调用，持有者不止一个时不改），终端同样取该进程自己的 `HC_TERMINAL_ID`，没有则为空。环境里有 `AGENT_RUNS_EXTERNAL` 的 agy（包装脚本续接的）不算：它作为运行列出，hook 本来也不登记它；`active` 表示该会话在所在终端当前活跃（同一终端若存在多个存活会话，仅 `updated_at` 最新者为 `true`）。未入驻 hook 的 `agy` 主控会结合 `presence/<id>.lock` 文件锁合成存活状态。

### 2.2 `AgentRun`（ls 与 show 共用的摘要）

```json
{
  "id": "codex-20261202-153000-12345",     // 外部 run：<kind>-<ts>-<pid>；内置子代理：claude-<id> / codex-sub-<tid> / agy-sub-<cid>
  "kind": "codex",                          // codex | agy | claude（引擎类型）
  "source": "external",                     // external（包装脚本）| subagent（内置子代理）
  "title": "后端：agent-runs CLI",           // Claude 子代理：meta.description；Codex：title/agent_path/nickname；agy：title/简报首行/agent_name
  "subtype": "exec",                        // external：mode；subagent：agentType / agent_role / agent_nickname / agent_name
  "model": "gpt-6.2-astra",                 // 可能为 null
  "effort": "max",                          // 可为 null；"default" 表示该模型自己的默认强度（面板显示「默认强度」）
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
  "resume_cmd": "codex-run -C /abs -r <session> \"...\"",   // 无 external_session 时 null；内置子代理为 null
  "terminal_resume_cmd": "cd /abs && codex resume --no-daemon <session>"  // 终端交互续接命令（无提示词占位）；内置子代理或无会话 id 时 null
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

步骤时间（只在 `show` 里给）：`at` 是这一步开始的时刻。Claude 取记录自带的 `timestamp`；Codex 和 agy 的事件没有时间，取包装脚本记下的到达时间 `events.times`（每行 `<该行结束处的字节偏移> <毫秒>`，由与 agent 并行的一个 perl 进程每 0.2 s 读一次 events.jsonl 写出，events.jsonl 本身不变；包装脚本收到 TERM 或已不在（被 KILL；包装脚本启动它时传入自己的 PID，它以父进程是否仍是该 PID 判断）时它读完余下内容后退出；之前的运行没有这个文件，则为 null）。`duration_s`：来源给出的（agy 的 `duration_seconds`）优先；先出现后完成的步骤（命令、工具、agy 的同一 step_index）取两次之间的间隔；只出现一次的步骤（模型输出）取与前一个事件的间隔。Codex/agy 的精度约 0.2 s。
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
- 发现：以只读方式（`mode=ro`，见下）读取 `state_5.sqlite`（`thread_spawn_edges` + `threads`）与 `thread_history_1.sqlite`（`thread_turns` + `thread_items`）。过滤掉父线程或自身 `originator == "Codex Desktop"` 的记录；交互式终端 Codex（`codex_cli_rs`）与 `codex-run`（`codex_exec`）派出的子代理都会列出。
- 其他工具的库（Codex、agy、opencode）一律以 SQLite 的只读模式打开（`file:…?mode=ro`），不写这些库：读写连接即使设了 `PRAGMA query_only`，在最后一个关闭时也会把该工具 WAL 里尚未合并的内容写进主库并删掉 WAL（工具没在运行时就会发生）。只读模式同样读得到 WAL 里的内容，只会更新 `-shm` 索引，与任何读者相同。WAL 模式的库没有 `-wal` 文件时（工具正常关库后会删掉它，agy 即如此），先建一个空的 `-wal` 再以 `mode=ro` 打开：较旧的 SQLite（macOS 自带的 3.51，即 Herdr 面板用的 python3）只读连接自己建不了 `-wal`，打不开这种库（`unable to open database file`）；较新的版本只读打开时本来就会建出空的 `-wal` 与 `-shm`，这里只是替旧版本做同样的事。空 `-wal` 不改动库的内容；读取照常加锁，工具同时启动、写入或做检查点都不影响读到的一致性（不用 `immutable=1`，它不加锁，工具在读取期间检查点会读到新旧混杂的页）。判断 WAL 模式看库文件头第 18、19 字节（均为 2）；路径先解析软链接，与 SQLite 找 `-wal` 的位置一致（如 `OPENCODE_DB` 指向软链接）。其他打不开的情况（如目录不可写且没有 `-shm`）与读写方式一样，按该来源的读取失败给警告。
- 归属：沿 `thread_spawn_edges` 向上追溯，若命中已登记的外部 `codex-run`（按 `external_session` 匹配）则沿用该外部 run 的 `session`、`terminal` 与存活状态：同一会话被 `-r` 续接过时，各次 run 记的是同一个 `external_session`，取子代理创建时（`threads.created_at_ms`）已开始的最后一次 run；若命中 `_registry/sessions/` 中的 Codex 会话则沿用该会话的终端与进程查活；否则视为未登记会话（交互式终端 Codex 的会话与终端绑定依赖 `~/.codex/hooks.json` 中的 `SessionStart` hook，需在 Codex 首次提示时同意信任后才生效，未同意前子代理仍会归属到该会话但 `terminal` 为 `null`）。
- 状态：按 `thread_turns` 最新一条的 `status` 判定：`completed`→`done`、`failed`→`failed`、`interrupted`→`killed`（原因“已中断”）、`inProgress` 或无 turn→若所属父会话已结束判 `orphaned`，否则按 `last_event_at` 套用 `running`/`quiet`/`stalled`（未登记且超 `stall_after` 判 `orphaned`）。
- 步骤与详情：`ls` 只查步数与最后一条 `thread_items`；`show` 取最近 N 条 `thread_items`（`commandExecution`、`agentMessage`、`reasoning`、`mcpToolCall`、`webSearch`、`fileChange`、`imageView`、`userMessage`、`subAgentActivity`、`collabAgentToolCall` 等），`final_preview` 取 `final_agent_item_id` 或最后一条 `agentMessage`；若 `rollout_path` 存在，尾读 `token_count` 汇总 tokens，必要时首读非加密 `agent_message` 补简报。

**OpenCode `events.jsonl`**（`opencode run --format json`，parser `opencode`）
- 每行一个完成的 part，都带 `sessionID`（→ external session）与毫秒 `timestamp`。
- 步骤的 `at` 取 part 自带的开始时间（`time.start`），没有时取事件的 `timestamp`。
- `tool_use`：`part.tool` 为 `bash`/`shell` → command（text 取 `state.input.command`），其他 → tool（text = 工具名 + 路径类或第一个字符串参数）。`state.status`：`completed` → ok（`state.metadata.metadata.exit` 非 0 → error，detail "退出码 N"）；`error` → error，detail 取 `state.error`；`pending`/`running` → running。耗时取 `state.time.end - start`。同一调用的多次更新按 `partID` 合并（`id` 是调用 id，有的模型每条消息都从 `functions.bash:0` 编号，跨消息会重复）；没有 `partID` 时用消息 id 加调用 id。
- `text` → message（同时累积为最终答复：最后一次工具调用之后的文本；工具调用会清掉此前的文本，之后没有文本则没有最终答复）；`reasoning` → reasoning；耗时取 `part.time`。
- `step_finish` → 累加 tokens（`tokens.input`、`output`、`cache.read`→cached、`reasoning`），`reason` 记为结果状态，结束时不是 `stop` 判 failed。
- `error`（如模型不可用）→ error 步骤，并使已结束的 run 判 failed（原因为错误消息）。
- 模型与强度：事件里没有，取 opencode 自己的会话库，以只读方式打开（`mode=ro`，同 Codex、agy 的库）。库的位置：声明了 `session_db_command` 的 runner（内置 opencode 为 `opencode debug paths`），包装脚本启动前在 `-C` 目录、带着声明的 `env` 运行它，取 `db` 一行记进登记的 `session_db`（runner 的 env 可能设了 `XDG_DATA_HOME` 或 `OPENCODE_DB`；`:memory:` 表示没有库可查）；没有这项时按 opencode 2.2.5 的规则从 CLI 自己的环境找：`$XDG_DATA_HOME/opencode/`（缺省 `~/.local/share/opencode/`）下的 `$OPENCODE_DB`（绝对路径则照用），缺省 `opencode.db`。查的是本次 run 时间范围内（登记的 `started_at` 到 `ended_at`，运行中则不设上限）该会话最近的一条回复：`session_message` 里 `type` 为 `assistant` 的行，`data.model` = `{"id","providerID","variant"}`，给出 `providerID/id` 与强度 `variant`；没有 variant 时为 `"default"`。按时间范围而不是按会话最新：续接同一会话的后一次 run 换了模型，前一次 run 仍显示它自己用的；续接后还没回复就失败的 run 不会拿到上一次的模型；也不依赖事件文件读了多少，`ls` 与 `show` 结果一致。运行中、以及没有经包装脚本收尾的（如被停止的）run，每次列表都查（整次列表每个库共用一个连接，等锁最多 0.2 s；出过一次库级错误，如被锁住或表结构不同，本次列表余下的 run 就不再查）；正常结束时包装脚本以 `digest --since <started_at>` 取回，写进登记（`model_actual`），不再查。查不到（没有库、表结构不同、还没有回复）时用登记里按 `-m` 记下的值，不报警告。这样没给 `-m` 时 opencode 用的默认模型、plan agent 另配的模型也能如实显示。注意：续接 opencode 会话而不给 `-m` 时，opencode 沿用该会话上次的模型（实测）。

**纯文本（parser `text`）**
- 每个非空行是一条 message 步骤（JSON 行也按文本）；最终答复为 stdout 全文；没有会话 id。

`resume_cmd`：`codex`/`agy`/`claude` 为 `<kind>-run -C <workdir> -r <session> "..."`；`agent-run` 的 run 在 `resumable` 且有会话 id 时为 `agent-run <kind> -C <workdir> -r <session> "..."`；其余为 `null`。

`terminal_resume_cmd`（主控会话、`lineage` 历史段与外部运行共用，无提示词占位，所有路径与会话 id 经 shell 转义；有工作目录时前置 `cd <dir> && `，无工作目录时省略）：
- `claude`：`claude --resume <session>`（会话 id 以 `-` 开头时写 `claude --resume=<session>`）；
- `codex`：`codex resume --no-daemon <session>`（将 `--no-daemon` 放在 `resume` 之后：未设 alias 时同样绕过共享守护进程；已设 `alias codex='codex --no-daemon'` 时不会触发全局 `--no-daemon` 重复报错；会话 id 以 `-` 开头时在之前插入 `--`）；
- `agy`：`agy --resume <session>`（会话 id 以 `-` 开头时写 `agy --resume=<session>`）；
- `agent-run`：登记含 `"terminal_resume"` 键时严格按其模板（`{}` 换为会话 id，为 `null` 或没有一项含 `{}` 时为 `null`）。命令里不带 runner 声明的 `env`，以免其中的密钥进登记或剪贴板；靠 `env` 指定会话库位置的 runner（如设了 `XDG_DATA_HOME`、`OPENCODE_DB`），在终端续接前要自己设好同样的环境，否则找不到会话。升级前的历史记录不含该键，为 `null`：那时的 runner 可能是用户自己覆盖的 opencode，不猜命令，包装脚本续接（`resume_cmd`）照旧可用；
- 内置子代理与尚无会话 id 的外部运行恒为 `null`。`lineage` 历史段优先使用祖先会话自身的 `host` 与 `cwd`，祖先登记缺失时沿用当前链上子会话的 `host` 与 `cwd`。

**Gemini（`agy`）内置子代理**（`$ANTIGRAVITY_APP_DATA_DIR`，缺省 `~/.gemini/antigravity-cli`）
- 发现：以只读方式（`mode=ro`）读取 `conversation_summaries.db` 中 `parent_conversation_id`（或 `conversation_parents`）非空的记录，配合 `brain/<conversation_id>/.system_generated/logs/transcript.jsonl`。
- 子代理不是会话：agy 也为子代理的对话触发 `SessionStart`（同一进程、同一终端，晚于根会话），登记里因此有它。`conversation_summaries.db` 记有父对话（`parent_conversation_id` 或 `conversation_parents.parent_id` 非空）的 `agy` 登记会话在列表开始前即剔除：不列出、不参与同进程只留当前会话的判定、下面的归属也不会停在它上面。在子代理里启动的包装脚本把子代理的对话记作 `parent_session`，列表读入时（不改登记文件）同样沿父链改归最近的登记祖先，没有则归根对话。两类父关系在同一读事务里读取。读不了库时不剔除、不改归（子代理列表照常报告）。
- 归属：沿父会话链向上追溯，优先匹配外部 `agy-run`（多次 run 同一会话时，同上取子代理创建时已开始的最后一次；创建时间取 `brain/<id>/` 目录的创建时间，系统不记录时退回 `last_modified_time`）或 `_registry/sessions/` 中的 `agy` 会话；若均未命中，对 `presence/<root_id>.lock` 做非阻塞 `flock` 探测判断父 `agy` 进程是否存活。
- 状态：`killed`→`killed`（“已停止”）；`status == "CASCADE_RUN_STATUS_IDLE"` 且非 `not_fully_idle`→`done`；运行中时若父会话已结束判 `orphaned`，否则套用 `running`/`quiet`/`stalled`。
- transcript 解析：首行 `SYSTEM_MESSAGE` / `USER_INPUT` 提取简报与 `started_at`（截断读取时补读首行以保留标题）；`PLANNER_RESPONSE` 累加 `input_tokens`/`output_tokens`/`cache_read_tokens`，把 `tool_calls` 记为 `tool` 步骤（与后续 `GENERIC` 配对计算耗时和错误状态），其中 `send_message` 的 `Message` 与最终 `content` 作为回复文本（优先取 `send_message` 放进 `final_preview`）。

### 2.5 状态判定（`state`）

外部 agent（登记 state 为 `running` 时，先查活）：
- 查活：对所有登记为 running 的 run，**一次** `ps -o pid=,stat=,lstart= -p <pid,...>`；pid 存在、不是僵尸（`stat` 以 `Z` 开头：已退出、父进程尚未回收，如 Codex 的 app-server 守护进程不回收它启动的 app-server）且 lstart 与 `wrapper_lstart` 相同才算存活。会话进程查活同此。
- 存活：
  - 最近事件是含 `Reconnecting` 的 `error`：距该事件文件 mtime 超过 `reconnect_stall` → `stalled`（reason "重连超过 N 分钟"），否则 `reconnecting`；
  - 否则按 `now - last_event_at`：`< quiet_after` → `running`；`< stall_after` → `quiet`；否则 `stalled`。
  - 若当前处于 `running` 或 `quiet`，进一步检查最近 12 步中的动作步骤（`command | tool | error`，排除 `Reconnecting` 错误，跳过穿插的 `message`/`reasoning`）：若末尾连续出现 `>= 3` 次规范化文本相同的失败步骤，判为 `stalled`（reason `"连续 N 次重复失败：<摘要>"`）。
- 不存活 → `orphaned`（reason "进程已不在，未登记结束"）。
- 登记为 `done`：`exit_code==0`，且（agy）`result.status` 为 SUCCESS /（外部 claude 与 parser claude）为 success /（parser opencode）最后的 `reason` 为 stop、没有 `error` 事件、`final.md` 非空 → `done`；final.md 为空 → `failed`（reason "没有最终答复"）。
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
| failed（agy / claude / opencode 结果非成功） | `结果状态 <status>` |
| killed | `收到 SIGTERM`（按 signal） |
| orphaned（外部） | `进程异常退出，未正常结束` |
| orphaned（Claude） | `所属会话已结束，子代理未完成` |
| running / done | null |

## 3. Herdr 面板（`mods/agent-runs/`）

- 只调用 CLI：`exec(<home>/.local/bin/agent-runs, ["ls","--json", ...])`、`show`、`stop`。不直接解析事件文件。
- 刷新：有未结束的 run 时每 2.5 s 一次 `ls`；全部结束时 10 s；另 `watchFolder(_registry)` 触发即刷（runs 与 sessions 都在其下）；刷新进行中再有请求则结束后补一次。窗口不可见时定时和监听都暂停。所有 IO 在 `cx.spawn` 里，`render` 只读内存状态；`checking()` 时不启动任何 IO。
- 范围：默认"本会话"——自动绑定并跟随当前聚焦终端（`focused().terminal`）里处于 `active` 状态的会话；终端只用来找到其中的进程，当前会话以进程自己的说法为准。Herdr 的窗格信息显示该终端前台是 shell（`program.shell`）且没有 Agent 报告状态（`status`、`app` 都为空）时，视为终端里没有运行中的 Agent：其上的会话即使列表仍说 `active` 也不绑定、不排在"全部"前面、登记里的主控会话及其运行 `跳转终端` 置灰（提示"该终端里已没有运行中的 Agent"）；不在登记里的不受此限：在 shell 里直接跑的包装脚本及其子代理（子代理以外部 run 的线程作会话），前台本来就是 shell；独立详情窗不载入会话列表，也不作此判断。取不到该终端的窗格、或会话没有终端时以列表的 `active` 为准。用 shell 脚本包装启动的主控前台也是 shell，但 Claude Code、Codex、agy 运行时都向 Herdr 报告状态，不落入此判断。"本会话"包括该会话经 /clear、/branch 而来的更早各段（`lineage`）：当前会话照旧列在前面；更早各段在一条分隔线之后由近到远各成一段，段头为 `/clear 前 · 18:16 · 71e573df`（/branch 为 `/branch 前`；非今天的时刻带日期），悬停说明接续关系与"只列此前启动的运行"。每段只含 `until` 之前启动的运行；默认只列还在跑的、到 /clear 或 /branch 时还在跑而之后才结束的（成败都列）、结束时刻不明的（异常中断：最后输出的时刻不说明它何时停）和置顶的，其余收起为段头右侧的 `已结束 N 项（M 项失败）▸`，点开为 `收起 ▾`；按状态筛选时全部展开。当前会话自己还没有运行而更早各段有时，先给出当前会话的分组标题和"/clear 后暂无新运行"（或 /branch）。退出 claude 再新开的会话不接续旧会话，旧运行只在"全部"里；跟随终端时若"本会话"为空（当前会话连同更早各段都没有运行，或终端里没有活跃会话），提示下方给出该终端里更早另一段对话的入口 `此终端之前的会话 3c067ed2 有 17 个运行（1 个仍在运行）` 与按钮 `查看该会话`（固定查看它，同上）。取 `hc_terminal` 为该终端、不在当前会话链上、固定查看时会列出可见运行（含它更早各段的）的会话里最近活动的一个：登记更新与它会列出的运行（含已隐藏的）最后时刻取较晚，并列时取接续者（经 /clear、/branch 由另一候选而来的那个）；个数按固定查看时会列出的可见运行计。点按钮时清掉状态筛选。固定查看某会话时不给这个入口。也可在"全部"视图点击会话分组标题固定查看特定会话（同样带上它的更早各段；面板记住见过的 `lineage`，24 小时列表不再列出该会话时仍按它找更早各段），或切回"全部"。"全部"视图里由 /clear、/branch 而来的会话，分组标题下另起一行注明 `↳ /clear 自 71e573df`。
- 列表：顶部状态汇总；按会话分组（分组标题带主控类型 Claude/Gemini/Codex 与终端；右侧提供 `复制续接命令`（有 `terminal_resume_cmd` 且会话不在运行时显示：会话仍 `active`、其终端仍在（Herdr `terminals()` 里有，含「Send back」停放而没有窗格的）且不是空闲 shell 时不给，去它的终端即可，另开一份会和它冲突；终端已关而登记仍活跃的（如 Codex 共享守护进程里的会话）照给，这时跳转已不可用；点击复制到剪贴板，悬停预览完整命令；面板记住见过的会话续接命令，24 小时列表不再列出该会话时仍可用；「本会话」的 `/clear 前`/`/branch 前` 段头与空态「此终端之前的会话」提示也提供该入口，且在所有运行隐藏或按状态筛选为空时仍保留当前会话头）与 `跳转终端 ↗`（仅在目标会话当前仍 `active`，或该终端当前的会话由它经 /clear、/branch 而来，且对应终端在 Herdr 中存在时才可点击跳转，否则置灰禁用））；未结束的在前；已结束的折叠为"更早 (n)"。支持仅限本面板视图的非破坏性管理（存入 `localStorage` `agent-runs.prefs`，不改底层日志）：置顶（`★`，置顶的已结束项永不折叠）、隐藏（`⊘`，底栏可切换显示/全部恢复）、行内重命名（`✎`）。
- 详情：头部带衍生遥测条（耗时/步数、输入与缓存命中率、输出与估算 `tok/s`、推理 token）；动态（时间线，从旧到新，连续 `>=2` 条已完成的只读/检索工具步折叠为卡片，运行中与报错永不折叠；`reasoning` 思考步可展开/折叠；空文本 `message` 显示 `（无文本输出）`；每步右侧为"开始时刻 · 耗时"，打开或停在底部时跟随最新一步）/ 简报 / 结果 / stderr（仅外部 run 显示）四页；动作：运行中外部 run 提供二次确认的“停止”按钮（`SIGTERM` 超时后显示“强制终止 (KILL)”按钮，传 `--force --timeout 0`）、跳转终端（同样受会话 `active` 与终端存在性门控）、打开目录、复制路径、复制续接命令（仅外部 run 显示：同时具备 `terminal_resume_cmd` 与 `resume_cmd` 时弹出菜单可选「在终端中继续（交互）」或「包装脚本续接（非交互）」，仅具备其一时直接复制）；可展开成整页标签。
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
4. 性能：2 MiB events.jsonl + 20 条记录，`ls --json` < 200 ms（测试取连续 3 次中最快的一次，排除机器繁忙时的偶发抖动）。

人工（我做）：在 Herdr 里真跑 codex-run、agy-run 和一个 Claude 后台子代理，面板 3 s 内反映状态；`kill -9` 包装脚本后 10 s 内显示"异常中断"；Claude 主控仍收到完成通知、`final.md` 正常。
