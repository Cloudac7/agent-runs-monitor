# agent-runs-monitor

**English** | [中文](README.zh-CN.md)

A real-time monitoring panel for [Herdr](https://herdr.dev), paired with a lightweight CLI and non-interactive wrapper scripts, for tracking background agents and built-in subagents spawned by Claude Code, Codex CLI, and Antigravity CLI (`agy`, Gemini). When a primary agent dispatches long-running work to external agents or subagents, this tool makes every run visible in one sidebar—showing live steps, stalls, token usage, prompts, results, and controls to jump to the terminal or stop a run cleanly.

![Agent Runs panel in Herdr](preview.png)

## What's Included

- **CLI (`bin/agent-runs`)**: Single-file Python 3.9+ CLI (standard library only) that aggregates built-in subagents and registered external runs, tracks process liveness and stalls, and stops external runs cleanly (`ls`, `show`, `stop`, `digest`, `hook`).
- **Wrapper scripts (`scripts/`)**:
  - `codex-run` — non-interactive wrapper for Codex CLI (`codex exec` / `codex exec review` / `codex exec resume`)
  - `agy-run` — non-interactive wrapper for Antigravity CLI (`agy --print`, Gemini)
  - `claude-run` — non-interactive wrapper for Claude Code (`claude -p`)
  - `agent-run` + `scripts/runners.json` — declarative generic wrapper for other CLIs (ships with `opencode` built in; extend via `~/.config/agent-runs/runners.json`)
  - `agent-run-registry.sh` — shared helper sourced by all four wrappers for atomic run registration, `-T` title extraction, event arrival timestamping, and signal forwarding
- **Herdr panel (`mods/agent-runs/`)**: Right-hand dock panel (`Agent 运行`, default width 380 px) that reads data exclusively through `agent-runs --json`. Also opens as a full-page tab or a floating pinned window for a single run.
- **Host hooks (Claude Code, Codex CLI, `agy`)**: `SessionStart` hooks map each host session to its Herdr terminal (`$HC_TERMINAL_ID`), and subagent hooks (`SubagentStart` / `SubagentStop` / `PostToolUse`) touch ping files so the panel refreshes immediately.

## Requirements

- **macOS**: Developed and tested on macOS. Other platforms are unverified (the panel uses macOS `open` to open run directories and files, the wrappers use macOS-bundled `/usr/bin/perl` for arrival timestamps and timeouts, and the CLI/installer use BSD `ps` and `mv -h`).
- **Herdr**: Required for the sidebar panel and terminal binding. (The CLI and wrapper scripts can also be used standalone without Herdr.)
- **Core tools**: `bash` (compatible with macOS built-in bash 3.2), `jq`, and **Python 3.9+** (standard library only; no `pip` dependencies).
- **Agent CLIs (all optional)**: Claude Code (`claude`), Codex CLI (`codex`), Antigravity CLI (`agy`), and OpenCode (`opencode`). Install whichever ones you use—each is supported independently.

## Installation

### Option A: Install via Herdr

Ask Herdr's agent to add this mod, giving it this folder's GitHub URL (the panel is the `agent-runs-monitor/` folder of the `herdr-agents` repository):

```text
https://github.com/Cloudac7/herdr-agents/tree/main/agent-runs-monitor
```

It will also be listed on [herdr.dev/mods](https://herdr.dev/mods) once published.

Because this panel depends on the `agent-runs` CLI, wrapper scripts, and host hooks, copying only `mods/agent-runs/` is not enough. [`RECIPE.md`](RECIPE.md) instructs Herdr's agent to review the recipe and repository files first, check whether an `agent-runs` mod or an unrelated `~/.local/bin/agent-runs` binary already exists, inform you of the external programs and files it touches, and then clone the repository into a persistent directory and run `./install.sh` (which copies the mod into Herdr as well).

### Option B: Manual Installation

```bash
git clone https://github.com/Cloudac7/herdr-agents.git
cd herdr-agents/agent-runs-monitor
./install.sh
```

Make sure `~/.local/bin` is in your `PATH`, and keep the cloned repository in place (the CLI and wrapper scripts are symlinked to it). `./install.sh` is idempotent—you can re-run it after `git pull` to refresh the copied Herdr mod files or pick up newly installed CLI config directories.

### What `./install.sh` Does

1. **Creates state directories**: `~/.local/bin`, `~/.claude/scripts/.agent-runs-backup`, `~/.cache/agent-runs/_registry/runs`, and `~/.cache/agent-runs/_registry/sessions`. (Note: creating the backup directory also creates `~/.claude/scripts/`, even if Claude Code is not installed yet.)
2. **Symlinks the four wrapper scripts**: Symlinks `codex-run`, `agy-run`, `claude-run`, and `agent-run` into `~/.local/bin/` and `~/.claude/scripts/`. Any pre-existing files or symlinks are backed up under `~/.claude/scripts/.agent-runs-backup` first, and replacement uses atomic symlink rename so running wrapper processes are unaffected.
3. **Symlinks the CLI**: Symlinks `bin/agent-runs` to `~/.local/bin/agent-runs`. (Also removes legacy `agent-runs-mcp` symlinks and registrations if upgrading from an older version.)
4. **Copies the Herdr mod**: If `${HERDR_APP_HOME:-~/.config/herdr-app}/mods` exists, copies `mod.json`, `main.js`, and `icon.svg` into `${HERDR_APP_HOME:-~/.config/herdr-app}/mods/agent-runs/` (Herdr does not load symlinked mod directories; note that existing files of those names in that folder are overwritten without backup). A newly installed mod docks on the right on next Herdr startup, or can be opened from the command palette by searching `Agent 运行`. If Herdr is not installed, this step is skipped.
5. **Registers hooks** (backing up existing config files before editing):
   - **Claude Code** (`~/.claude/settings.json`): adds `SessionStart`, `SubagentStart`, and `SubagentStop` hooks (creates the file if absent). Applies to newly started sessions; already-running Claude sessions are still discovered via `~/.claude/sessions`.
   - **Gemini / `agy`** (`~/.gemini/config/hooks.json`): if `~/.gemini` exists, adds an `"agent-runs-monitor"` entry with `SessionStart` and `PostToolUse` (`invoke_subagent|swarm`) hooks.
   - **Codex CLI** (`~/.codex/hooks.json`): if `~/.codex` exists, adds `SessionStart` and `SubagentStop` hooks.

### Uninstalling

```bash
./install.sh --uninstall
```

This removes the `~/.local/bin/agent-runs` symlink, restores any backed-up wrapper scripts or symlinks (or removes the symlinks if nothing existed before), removes the copied mod files (and Herdr-generated `gpui-kit.d.ts` / `jsconfig.json`) from the installed Herdr mods directory (`${HERDR_APP_HOME:-~/.config/herdr-app}/mods/agent-runs/`, remembered from installation if `HERDR_APP_HOME` is unset, deleting the directory if empty), and strips only the hooks added by this project from `~/.claude/settings.json`, `~/.gemini/config/hooks.json`, and `~/.codex/hooks.json` (deleting a hook file if `./install.sh` created it and it is now empty).

The registry and run artifacts under `~/.cache/agent-runs/` are left intact; remove that directory manually if you want a complete cleanup.

## First-Time Setup

### 1. Approve the Codex CLI Hook Trust Prompt

The first time Codex CLI loads newly added hooks from `~/.codex/hooks.json`, it displays a one-time trust/approval prompt. **You must approve this hook** so `SessionStart` can register Codex sessions and bind them to their Herdr terminal.

Before approval (or for Codex sessions that were already open prior to installation), built-in Codex subagents are still discovered and attributed to their session via `~/.codex/state_5.sqlite`, but the session will have no terminal binding (`terminal: null`)—so the panel's current-session view will not auto-bind to it and **Jump to terminal** will be unavailable. Restart or resume the session after approving.

### 2. Start Interactive Codex with `codex --no-daemon`

When launching Codex interactively in a terminal, start it with `--no-daemon` (for example, add an alias in `~/.zshrc`):

```bash
alias codex='codex --no-daemon'
```

Why this matters:

- Plain `codex` attaches to Codex's shared `app-server` daemon, and the `SessionStart` hook runs inside that daemon process.
- The hook then records the daemon's PID and whichever terminal originally started the daemon, causing the panel to bind new Codex sessions to the wrong terminal.
- Herdr's built-in Codex launcher already passes `--no-daemon`.
- **Caveat**: `codex queue` does not accept `--no-daemon`. Once the alias is set, bypass it with `command codex queue ...`.

## Usage

### Herdr Panel (`Agent 运行`)

The panel runs in three layouts: the right-hand **dock panel** (default 380 px), a **full-page tab** (click `⤢` in the header, or run `Agent 运行：整页查看` from the command palette), and a **floating pinned window** for a single run (click `⧉` in the detail header). Command palette entries also let you toggle the dock panel (`Agent 运行：显示/隐藏右侧面板`) or reset its default width (`Agent 运行：恢复右侧面板默认宽度`).

- **Two views — `本会话` (Current Session) and `全部` (All)**:
  - **`本会话`** (default in the dock) automatically follows the active agent session in the currently focused Herdr terminal. If the terminal has returned to an idle shell with no active agent, stale sessions are not bound.
  - For Claude Code sessions, `本会话` also tracks `/clear` and `/branch` lineage: earlier segments appear below a divider (`/clear 前` / `/branch 前`), showing runs started before the transition. Runs still running, finishing after the transition, orphaned, or pinned remain visible; runs that finished before the transition collapse into `已结束 N 项 ▸`.
  - If the current session has no runs yet, but an earlier separate session in the same terminal does, the panel offers a one-click `查看该会话` button to pin it.
  - **`全部`** shows all terminals and sessions grouped by session (displaying project/directory, engine `Claude` / `Gemini` / `Codex`, terminal ID, and short session ID). Clicking any session group header pins that session into `本会话` view; click `✕` next to the session badge (or focus another terminal) to return to auto-following.
- **Status summary, filtering, and history**:
  - Click any status bucket in the top bar (`运行中`, `疑似卡住`, `已完成`, `失败`, `已停止`) to filter; click again to clear.
  - By default, active runs and runs from the last 24 hours are shown, and older finished runs beyond the 4 most recent collapse into `更早结束的 N 项 ▸`. Toggle `显示全部历史` at the bottom to load older history.
  - Runs are classified into 8 states: `运行中` (`●`), `重连中` (`↻`), `暂无输出` (`○`, quiet), `疑似卡住` (`!`, stalled due to inactivity, long reconnect, or ≥ 3 consecutive identical action failures), `已完成` (`✓`), `失败` (`✗`), `已停止` (`■`), and `异常中断` (`✗`, orphaned).
- **Detail pane**:
  - Header displays status, reason, model/mode/effort/sandbox, and a telemetry strip (elapsed time, step count, input tokens & cache hit %, output tokens & estimated `tok/s`, reasoning tokens).
  - Tabs: `动态` (timeline from oldest to newest, up to the last 200 steps; auto-scrolls when at the bottom; folds ≥ 2 consecutive completed read/search tool steps into collapsible cards; expandable `思考` reasoning blocks), `简报` (prompt Markdown), `结果` (final reply Markdown), and `日志` (`stderr`, external runs only).
- **Actions**:
  - **Jump to terminal (`跳转终端 ↗`) & resume session (`复制续接命令`)**: Focuses the Herdr terminal hosting the session (enabled only when the session or its `/clear` / `/branch` successor is active and its terminal still exists), or copies an interactive terminal command (`cd <dir> && claude --resume <id>`, `cd <dir> && codex resume --no-daemon <id>`, `cd <dir> && agy --resume <id>`) to continue the host session—or any `/clear` / `/branch` historical segment—in a terminal. The copy link is hidden while the session is still running; use `跳转终端 ↗` to return to it instead.
  - **Stop (`停止`)**: Available for running external runs (built-in subagents must be interrupted inside their host session). Uses two-step confirmation (`停止` → `确认停止？`, sending `SIGTERM`); if `SIGTERM` times out, offers `强制终止 (KILL)` to freeze and `SIGKILL` the entire process tree.
  - **Files & resume**: Open the active tab's file (`prompt.md`, `final.md`, or `stderr.log`, when present), open the run directory (`打开运行目录`), copy the directory path (`复制目录路径`), or click `复制续接命令` on resumable external runs to copy either an interactive terminal resume command (no prompt placeholder) or the non-interactive wrapper resume command (`codex-run` / `agy-run` / `claude-run` / `agent-run`).
- **Non-destructive panel organization** (stored locally in `localStorage` under `agent-runs.prefs`; never alters logs):
  - **Pin (`★` / `☆`)**: Pins a run to the top of its list and keeps finished runs from collapsing.
  - **Hide (`⊘` / `◉`)**: Hides a run from the list without deleting files; toggle hidden items or restore all (`全部恢复`) from the footer.
  - **Inline rename (`✎`)**: Sets a display alias up to 60 characters (panel-only; `Enter` saves, `Esc` cancels, clearing resets to the original title).
- **Notifications & Dock badge**:
  - Sends a Herdr notification when a run finishes (`done` / `failed` / `orphaned`) or enters `stalled` (skipping foreground built-in subagents, manually stopped runs, and runs that finish in under 30 seconds). Clicking the notification opens the run in a new tab.
  - The Dock badge shows the current number of `stalled` runs.

### Wrapper Scripts

All four wrapper scripts share a consistent interface: `-C DIR` (working directory), `-T TITLE` (up to 60 characters; defaults to `审查 <target>` in review mode, the first `#` Markdown heading, or the first non-empty line), `-m MODEL`, `-e EFFORT`, `-f FILE|-` (read prompt from file or stdin; can be combined with CLI prompt arguments), `-r ID|last` (resume session), `-o DIR` (artifact directory), `--no-preamble`, `--dry-run`, and `-h`. (In `agent-run`, `-m`, `-e`, and `-r` are accepted only when declared by the runner.)

Each run writes `prompt.md`, `events.jsonl`, `events.times`, `stderr.log`, `final.md`, and `session.txt` (plus `agy.log` for `agy-run`) to its artifact directory, and prints the exit code, `run_dir`, `session` ID (with a ready-to-use resume command when resumable), and full `final.md` to stdout when finished. By default, a short non-interactive preamble is appended to the prompt instructing the agent not to stop for questions and to list controller-level choices under `Pending decisions` (automatically disabled in `codex-run --review`; disable manually with `--no-preamble`). Headless `agy` denies whatever needs an approval and can then end a turn with no answer while exiting 0; `agy-run` reports such a run as failed, with exit code 4.

```bash
# Codex: run a task from a brief file with a custom title and output directory
codex-run -C "$PWD" -T "Backend: implement API" -f ~/runs/task1/brief.md -o ~/runs/task1/codex

# Codex: read-only verification using a faster model
codex-run -C "$PWD" -m gpt-6.2-sol -e medium -s read-only -T "Verify DOIs" \
  "Check every DOI in refs.bib and list invalid entries"

# Codex: code review against a base branch (also supports uncommitted or commit:<SHA>)
codex-run -C "$PWD" --review main

# agy (Gemini): read-only planning mode
agy-run -C "$PWD" --mode plan -T "Independent proposal" -f ~/runs/task1/brief.md

# agy (Gemini): resume the most recent conversation in the same working directory
agy-run -C "$PWD" -r last "Apply the agreed edits to the codebase"

# Claude Code: non-interactive run (e.g., invoked from another agent or script)
claude-run -C "$PWD" --mode plan -T "Audit concurrency" "Check src/ for race conditions"

# agent-run: list declared runners and whether each binary is installed
agent-run --list

# agent-run: run OpenCode in read-only plan mode, or specify model + effort variant
agent-run opencode -C "$PWD" --mode plan -T "Inspect src/" "Read src/ and flag the top 3 bug risks"
agent-run opencode -C "$PWD" -m provider/model -e high -T "Fix parser" "Fix the edge case in parser"
```

### `agent-runs` CLI

```bash
# List active runs and runs from the last 24h (table output; add --json for JSON)
agent-runs ls
agent-runs ls --json --terminal t2x
agent-runs ls --session <session-id>
agent-runs ls --since 7d          # supports 30m, 24h, 7d; or --all for full history
agent-runs ls --quiet-after 180 --stall-after 600 --reconnect-stall 180

# Inspect a single run (metadata, telemetry, timeline steps, previews, stderr tail)
agent-runs show <run-id>
agent-runs show <run-id> --json --events 200

# Stop a running external agent (SIGTERM with 5s default timeout; refuses built-in subagents)
agent-runs stop <run-id>
agent-runs stop <run-id> --force --timeout 0   # immediately freeze and SIGKILL the process tree

# Internal subcommands used by agent-run and host hooks
agent-runs digest <claude|opencode|text> <events.jsonl> [--session-db PATH] [--since MS]
agent-runs hook <session-start|ping|agy-session-start|agy-ping|codex-session-start>
```

To run the test suite (standard library `unittest`, no external test runner required):

```bash
python3 -m unittest discover -s tests
```

## Default Configuration

The table below lists the exact defaults implemented in `scripts/`. Model names such as `gpt-6.2-astra`, `gpt-6.2-sol`, and `gemini-4-neon-xhigh` are the author's own replaceable defaults—override them with flags, environment variables, or by editing the scripts.

| Wrapper | Default Model | Default Effort | Mode / Sandbox | Network & Web Search | Key Flags & Env Overrides |
|---|---|---|---|---|---|
| `codex-run` | `gpt-6.2-astra` | `max` (`low`\|`medium`\|`high`\|`xhigh`\|`max`\|`ultra`) | `workspace-write` (`read-only`\|`workspace-write`\|`danger-full-access`) | Network on in `workspace-write`; live web search on | `-m` / `$CODEX_RUN_MODEL`, `-e` / `$CODEX_RUN_EFFORT`, `--tier` (inherits `~/.codex/config.toml`), `-s`, `--no-net`, `--no-web`, `--add-dir`, `-i` |
| `codex-run --review` | `gpt-6.2-sol` | `high` | `read-only` (preamble disabled automatically) | Live web search on; `workspace-write` net flag not added under `read-only` | `-m` / `$CODEX_RUN_REVIEW_MODEL`, `-e` / `$CODEX_RUN_REVIEW_EFFORT`, `--tier`, `-s`, `--no-web` |
| `agy-run` | `gemini-4-neon-xhigh` (`gemini-4-neon-<EFFORT>`) | `xhigh` (`low`\|`medium`\|`high`\|`xhigh`) | `--mode auto` (`auto`\|`accept-edits`\|`plan`); terminal sandbox off, except under `plan`, whose commands run in it without prompting (they read the workspace, cannot write it, have no network); timeout `0` (unlimited) | Follows `agy` defaults | `-e` (Neon tier), `-m` / `$AGY_RUN_MODEL` (full model ID; overrides `-e`), `--mode`, `--sandbox`, `--yolo`, `--add-dir`, `-t` |
| `claude-run` | Inherits Claude Code config | `high` (`low`\|`medium`\|`high`\|`xhigh`\|`max`) | `--mode auto` (`auto`\|`acceptEdits`\|`plan`\|`dontAsk`\|`bypassPermissions`\|`manual`); `--permission-prompts none` | Follows Claude Code defaults | `-m` / `$CLAUDE_RUN_MODEL`, `-e` / `$CLAUDE_RUN_EFFORT`, `--mode`, `--yolo`, `--add-dir` |
| `agent-run opencode` | Inherits OpenCode config | Model default (OpenCode variant) | `--mode default` (`default`\|`auto`\|`plan`); runs with `--standalone` | Follows OpenCode defaults | `-m provider/model` (or `provider/model#<variant>`), `-e <variant>` (requires `-m`), `--mode`, `-a ARG` |

### Why These Defaults (and How to Change Them)

These defaults reflect the author's multi-agent workflow (detailed in [docs/PRACTICE.md](docs/PRACTICE.md)):

- **Codex**: `gpt-6.2-astra` at `max` effort handles deep research, reasoning, derivations, and chunked backend implementation; `gpt-6.2-sol` at `medium` or `high` effort handles faster retrieval, mechanical verification, and code review (hence the `--review` defaults). `-e ultra` activates maximum effort with automatic subtask delegation for especially difficult tasks, and `--tier` overrides `service_tier` (e.g., `priority` for Fast mode, inherited from `~/.codex/config.toml` when omitted).
- **agy (Gemini)**: Defaults to the Gemini 4 Neon family (`gemini-4-neon-xhigh`). Use `-e low|medium|high|xhigh` to tune the Neon tier, or `-m` to pick another model from `agy models`. Note that if `$AGY_RUN_MODEL` is set in the environment, it takes precedence over `-e` unless you pass `-m` or unset `$AGY_RUN_MODEL`.
- **`claude-run` and `agent-run opencode`**: Inherit each CLI's own default model so your existing configuration continues to apply.

To customize defaults persistently, export the environment variables above in your shell profile (or override a runner entry in `~/.config/agent-runs/runners.json`, or edit the scripts in `scripts/` directly).

### `codex-run` Proxy Handling (`NO_PROXY`)

When both `NO_PROXY` and `no_proxy` are empty, `codex-run` exports `NO_PROXY='*'` and `no_proxy='*'` so Codex connects directly instead of using an inherited `HTTP(S)_PROXY`.

- **Why**: When Claude Code spawns subprocesses, it passes down any `HTTP(S)_PROXY` configured in its environment. Codex's Responses WebSocket connection can fail through certain HTTP proxies or relays (`failed to connect to Responses WebSocket`).
- **How to route Codex through a proxy**: Ensure `HTTP(S)_PROXY` is configured and set `NO_PROXY` (or `no_proxy`) to a non-empty exclusion list that does **not** match the Codex endpoint (for example, `NO_PROXY=localhost`, not `*`). Any non-empty value stops `codex-run` from exporting `*`, while hosts matching `NO_PROXY` still bypass the proxy.
- **Commands executed by Codex**: If your `~/.codex/config.toml` uses `shell_environment_policy.inherit = "core"`, shell commands launched by Codex do not inherit proxy variables from `codex-run`. If you use `inherit = "all"` (Codex's default) and want commands run by Codex to use a proxy, explicitly configure both `NO_PROXY` and `no_proxy` in `shell_environment_policy.set` (tools like `curl` prefer lowercase `no_proxy`).

### Artifacts, Registry, and `runners.json`

- **Run artifacts**: Default to `~/.cache/agent-runs/<tool>-<YYYYmmdd-HHMMSS>-<pid>/`. Override per-run with `-o DIR`, or change the base directory with `AGENT_RUNS_DIR`.
- **Registry**: Stored in `~/.cache/agent-runs/_registry/` (`runs/`, `sessions/`, `processes/`, and ping files), independent of `-o` and `AGENT_RUNS_DIR`. Override with `AGENT_RUNS_REGISTRY`.
- **`runners.json` (for `agent-run`)**:
  - Built-in declarations live at `scripts/runners.json` (next to `agent-run`).
  - User declarations live at `~/.config/agent-runs/runners.json` (or `$AGENT_RUNS_RUNNERS`). When a runner name appears in both files, the user entry replaces the built-in entry completely.
  - Adding a new non-interactive CLI requires no wrapper code—declare its command, options, and output parser (`claude`, `opencode`, or `text`). For example, a tool that reads prompts from stdin and outputs plain text:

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

    See [`docs/SPEC.md`](docs/SPEC.md) §1.4 for the full schema.

## Localization

The Herdr panel UI text, wrapper script help/status messages, CLI table labels and `state_reason` strings, and [`docs/SPEC.md`](docs/SPEC.md) are currently in Chinese only.

## Related Documentation & License

- Multi-agent collaboration practice: [English](docs/PRACTICE.md) | [中文](docs/PRACTICE.zh-CN.md)
- Technical specification & acceptance criteria: [`docs/SPEC.md`](docs/SPEC.md) (Chinese)
- Herdr mod recipe: [`RECIPE.md`](RECIPE.md)
- License: [MIT](LICENSE) — Copyright (c) 2026 Cloudac7
