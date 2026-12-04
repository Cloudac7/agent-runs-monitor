# Agent Runs

A right-hand dock panel that shows, live, the work your coding agents hand off: the built-in subagents of Claude Code, Codex CLI and Antigravity CLI (`agy`, Gemini) sessions, and external agents started through the `codex-run`, `agy-run`, `claude-run` and `agent-run` wrappers. Each run is one row with its state, current step and elapsed time; selecting it opens a detail pane with the step timeline, the prompt, the final answer, token telemetry and controls to jump to the agent's terminal or stop the run. By default the panel follows the agent session in the focused terminal. The UI text is in Chinese.

![Agent Runs](preview.png)

## What you see

Dock mode, top to bottom (default width 380px, `place: right`, background `theme.chrome`, 13px text):

1. **Header** (12px side padding). Left: the 15px `icon.svg` (`theme.muted`), the bold title `Agent 运行`, and in the 本会话 view a dim 11.5px badge with the bound session's first 8 characters (or the terminal id), plus a `✕` when a session is pinned. Right: a segmented switch `本会话` / `全部` (6px-rounded `theme.surface` track, the selected segment on `theme.raised`), a `↻` refresh icon (`…` while loading) and a `⤢` icon that opens the panel as a full tab.
2. **Status bar** (12px text): one clickable count per non-empty bucket, `运行中`, `疑似卡住`, `已完成`, `失败`, `已停止`, the number in bold in the bucket's tone. Under it, in `theme.blocked`, any warnings from the CLI (a source it could not read).
3. **List** (scrolls). Runs grouped by session. A group header (11.5px, dim) shows the project name (or work directory, max 180px, truncated), then `· Claude|Gemini|Codex · <terminal> · 会话 <8 chars>`, and on the right `跳转终端 ↗` (45% opacity when it cannot jump). Each run row is two lines with a 2px left border (`theme.accent` when selected, `theme.blocked` when stalled, `theme.working` when pinned):
   - line 1: a 12px state glyph, an engine badge (10.5px, 1px border, 3px radius; text `#d97757` Claude, `#7aa2f7` Gemini, `#9ece6a` OpenCode, foreground Codex), `★` if pinned, the title (truncated), `已隐藏` if hidden, the subagent type (e.g. `Explore`; `general-purpose` is not shown), and the elapsed time (`45s`, `8m 12s`, `1h 04m`);
   - line 2 (12px, indented 18px): the current step while live (`$ cmd` in the terminal font for commands, `输出 · …` for text, `思考 · …` for reasoning), or the state and reason when stalled, reconnecting or finished; on the right, how long ago (`刚刚`, `20 秒前`, `12 分钟前`…).
   A 1px rule separates a group's live runs from its finished ones. Below the groups: `更早结束的 N 项 ▸` when finished runs were collapsed, then, in 本会话, the earlier parts of a Claude Code session (`/clear 前 · 18:16 · 1a2b3c4d`, with `已结束 N 项 ▸`), and a footer line `显示运行中及最近 24 小时 · 显示全部历史` (plus `已隐藏 N 项` / `全部恢复` when runs are hidden).
4. **Detail pane** (only when a run is selected; 56% of the panel height, 1px top border):
   - title row: glyph, engine badge, bold title, subagent type, then icons `☆`/`★` (pin), `✎` (rename), `⊘`/`◉` (hide/unhide), `⧉` (float), `✕` (close);
   - status line (state · reason · `最近活动 20 秒前` or `3 分钟前结束`), a dim spec line (model · mode · effort · sandbox, or `前台子代理`/`后台子代理` · effort);
   - a telemetry strip of 11px pills on `theme.surface`: `已运行`/`耗时` with the step count, `输入` with `缓存 N%` (green at 50% or more), `输出` with `N tok/s`, and `推理` when there are reasoning tokens;
   - tabs `动态`, `简报`, `结果`, and `日志` (external runs only), the active one underlined 2px in `theme.accent`;
   - the tab body (scrolls), then an action bar: `停止` (external live runs), a file button for the active tab (`打开简报文件`, `打开结果文件`, `打开日志文件`), `打开运行目录`, `复制目录路径`, `复制续接命令` (external runs), `跳转终端 ↗`.

Full-page tab (`⤢`, or the palette command `Agent 运行：整页查看`): a 340px column with the header and list on the left (1px right border), the detail pane filling the rest; it opens on `全部`. Floating window (`⧉`): a 560×600 overlay with only one run's detail pane.

## How it behaves

- **States.** Each run is in one of eight states, with a glyph and a Herdr agent tone: `运行中` `●` (working, pulses between 35% and 100% opacity every 1.4s), `重连中` `↻` (working), `暂无输出` `○` (working; its "ago" text is in the working color), `疑似卡住` `!` (blocked), `已完成` `✓` (done), `失败` `✗` (blocked), `已停止` `■` (idle), `异常中断` `✗` (blocked). The CLI decides the state; the panel never parses event files.
- **Order.** Live runs come first, pinned ones on top, then stalled, reconnecting, running/quiet, oldest first. Finished runs follow, newest first; only the 4 most recent stay visible (pinned ones never collapse), the rest go behind `更早结束的 N 项 ▸`.
- **本会话 (current session)** follows the agent session in the focused terminal: the most recently updated active session recorded for that terminal, unless Herdr shows the terminal at an idle shell. It lists that session's runs and, for Claude Code, the runs of the sessions it came from through `/clear` and `/branch` that started before the switch; runs still running, finishing after the switch, orphaned, or pinned stay listed, while runs that finished before the switch collapse behind `已结束 N 项 ▸`. When the session has no runs yet but an earlier separate session in the same terminal has, a `查看该会话` button pins that one. Focusing another terminal, or the `✕` next to the badge, unpins.
- **全部 (all)** lists every session; the session holding the focused terminal's active session comes first, then groups with pinned runs, then other active sessions. Clicking a group header pins that session and switches to 本会话. The chosen view is remembered (`localStorage` `agent-runs.scope`).
- **Filtering.** Clicking a bucket in the status bar shows only that bucket (and expands collapsed runs); clicking it again clears it. `显示全部历史` reloads with `ls --all`; by default the list holds live runs and the last 24 hours.
- **Selecting a run** opens the detail pane on `动态` while live, `结果` when done, `日志` when an external run failed or was stopped. `动态` lists steps oldest to newest and sticks to the newest while scrolled to the bottom; two or more consecutive finished read/search tool steps fold into one card (`N 项查看/检索`), reasoning steps are folded `思考` cards; only the last 200 steps are loaded.
- **Stopping** (external runs only): `停止` turns into `确认停止？` for 4 seconds; confirming sends SIGTERM through `agent-runs stop`. If the run is still exiting after 5 seconds, `强制终止 (KILL)` appears and freezes and kills the whole process tree.
- **Jump to terminal** focuses the run's Herdr terminal, enabled only while that terminal exists and still hosts the session (or the session it continued into through `/clear` or `/branch`); the tooltip says why it is disabled.
- **Pin, hide, rename** only change the panel (stored in `localStorage` under `agent-runs.prefs`). Rename takes up to 60 characters; Enter saves, Esc cancels, an empty name restores the original. Hidden runs show at 60% opacity when `已隐藏 N 项` is toggled on.
- **Notifications.** When a run finishes (`done`, `failed`, `orphaned`) or becomes stalled, Herdr shows a notification titled like `Codex已完成` with the run's title and reason; clicking it opens the run in a new tab. Foreground subagents, stopped runs and runs shorter than 30 seconds are skipped; each event is announced once across panel copies. The dock badge shows the number of stalled runs.
- **Refresh.** Every 2.5s while any run is live, every 10s otherwise, and at once when the registry folder changes (subagent hooks touch it). A hidden panel does not refresh.

## Built from

- `mods/agent-runs/mod.json`: `place: right`, `size: 380`, title `Agent 运行`, three palette entries: `layout.toggle {id: agent-runs}`, `layout.resize {id: agent-runs, px: 380}`, `tab.new {name: "Agent 运行", mod: agent-runs, props: {expanded: true}}`.
- `mods/agent-runs/main.js`: one `View` (`gpui-kit` `View`, `div`, `svg`; `gpui-base` `h_flex`, `v_flex`, `ScrollHandle`, `TextView.markdown` for the prompt and answer, `InputState` / `Input` for rename). Props: `expanded` (full tab), `pin: <run id>` (single-run view, floating or in a tab), `tab` (the pinned view lives in a tab and has no close icon). Herdr functions: `exec`, `watchFolder`, `focused`, `panes`, `run("pane.focus", {terminal})`, `run("tab.new", …)`, `openOverlay` / `closeOverlay`, `notify`, `setBadge`, `shared` / `setShared` (notification de-duplication), `theme`, `settings` (terminal font for commands), `window`, `home`, `checking`.
- Programs it runs through `exec`: `~/.local/bin/agent-runs` (`ls --json [--all]`, `show <id> --json --events 200`, `stop <id> [--force --timeout 0] --json`), `mkdir -p` for the registry folders, and macOS `open` for the run directory and files. It does not reach the network.
- `mods/agent-runs/icon.svg`: the header icon.
- The data comes from the repository's CLI `bin/agent-runs` (Python 3.9+, standard library only). It reads and writes its own registry under `~/.cache/agent-runs/_registry` (`main.js` ensures `runs/` and `sessions/` exist; `agent-runs ls` writes `processes/<pid>.json` for already-running Claude sessions; `agent-runs stop --force` updates `runs/<id>.json`), reads run directories under `~/.cache/agent-runs`, and reads external agents' own state—Claude Code's `~/.claude` (sessions and transcripts), Codex's `~/.codex` (`state_5.sqlite`, `thread_history_1.sqlite`, session logs), agy's `~/.gemini/antigravity-cli`, and opencode's database—read-only (SQLite `mode=ro` updates `-shm` and may create an empty `-wal` file when a WAL database lacks one, without modifying database contents). The wrappers in `scripts/` register external runs; hooks installed into Claude Code, Codex and agy map each session to its Herdr terminal (`HC_TERMINAL_ID`) and touch the registry so the panel refreshes.

## Watch out

- **Do not copy only `mods/agent-runs/`.** Without the CLI the panel shows `找不到 agent-runs 命令`. Resolve the active Herdr home (`${HERDR_APP_HOME:-~/.config/herdr-app}`). **Check whether `<herdr-home>/mods/agent-runs` already exists before running `./install.sh`**: if it does, stop and ask the user whether to upgrade or overwrite it, because `./install.sh` overwrites `mod.json`, `main.js`, and `icon.svg` in `<herdr-home>/mods/agent-runs` without backing them up. Otherwise (or once the user approves), clone the repository and run `./install.sh` with `HERDR_APP_HOME` preserved: it symlinks `agent-runs` and the four wrappers into `~/.local/bin` (and `~/.claude/scripts`), copies the mod into `${HERDR_APP_HOME:-~/.config/herdr-app}/mods/agent-runs` (Herdr does not load a symlinked mod folder), and adds hooks to `~/.claude/settings.json`, `~/.codex/hooks.json` and `~/.gemini/config/hooks.json` (the last two only when those folders exist), backing up the pre-existing wrapper scripts and hook config files it changes. `./install.sh --uninstall` reverses it. Tell the person all of this before running `./install.sh`.
- The mod runs programs (`agent-runs`, `mkdir`, `open`), writes to its own registry under `~/.cache/agent-runs/_registry` (`runs/`, `sessions/`, `processes/`), and—through the CLI—reads external agent files outside its folder: `~/.cache/agent-runs`, `~/.claude`, `~/.codex`, `~/.gemini`, and opencode's data folder (opening SQLite databases with `mode=ro`, which touches `-shm` and may create an empty `-wal` file for WAL-mode databases that lack one).
- macOS only so far (`open`, and `/usr/bin/perl` in the wrappers). Needs `bash`, `jq` and Python 3.9+; each agent CLI is optional.
- Codex asks once to trust the new hooks; until the person accepts, Codex sessions are listed without a terminal, so 本会话 cannot follow them and `跳转终端` is off. Start interactive Codex with `codex --no-daemon`: plain `codex` runs the session hook inside Codex's shared app-server, which records the wrong terminal.
- Hooks apply to sessions started after installing; Claude Code sessions already running are still found through `~/.claude/sessions`.
- Built-in subagents cannot be stopped from the panel (interrupt them in the host session), and `复制续接命令` is off for them.
- Titles truncate to one line; the rename limit is 60 characters; the detail timeline holds the last 200 steps; finished runs collapse beyond 4; notifications skip runs shorter than 30 seconds.
- All UI text is Chinese.

## Done when

- `herdr-app check "${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/agent-runs"` passes, and the panel docks on the right at 380px with the title `Agent 运行`.
- `codex-run -C "$PWD" -s read-only -T "smoke" "Say hi"` (or `agy-run` / `claude-run`) appears within a few seconds as `● 运行中` with its current step, then turns `✓ 已完成`, and a Herdr notification appears if it ran 30 seconds or longer.
- With a Claude Code session in the focused terminal, 本会话 shows that session's badge, and a subagent it starts shows up under it; switching to 全部 lists every session, and clicking a group header pins it.
- Selecting a run opens the detail pane; `结果` shows the final answer as Markdown, and `打开运行目录` opens the run directory in Finder.
- On a live external run, `停止` → `确认停止？` ends it and the row becomes `■ 已停止`.
- `跳转终端 ↗` focuses the terminal that hosts the session.
- Pin, hide and rename survive reopening the panel.
