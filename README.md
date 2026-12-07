# herdr-agents

English | [简体中文](README.zh-CN.md)

Two [Herdr](https://herdr.dev) add-ons for working with coding agents, in one repository.

| Folder | What it is | License |
|---|---|---|
| [`agent-runs-monitor/`](agent-runs-monitor/) | **Agent Runs**: a live panel of the work your coding agents hand off (Claude Code subagents, Codex CLI, agy/Gemini and other CLIs), the `codex-run`, `agy-run`, `agent-run` and `claude-run` wrappers that start that work, and the `agent-runs` CLI. It was the repository `agent-runs-monitor`, whose history it keeps. | MIT |
| [`agent-usage/`](agent-usage/) | **Agent usage widget**: the agents' limits in the sidebar and a dialog of where the tokens went, modified from the agent-usage mod of [Herdr Power Tools](https://github.com/stefanoginella/herdr-powertools). Each agent's row shows its 5-hour window, its weekly one, both or nothing; the readings of Claude, Codex, Gemini and AGY are fixed; the interface is in Chinese. With it, a Claude Code statusline script that records Claude's limits. | Apache-2.0 |

## Install

```sh
git clone https://github.com/Cloudac7/herdr-agents.git
cd herdr-agents
```

**Agent Runs**: run `agent-runs-monitor/install.sh`. [Its README](agent-runs-monitor/README.md#installation) says what it changes and how to install it through Herdr instead.

**Agent usage widget**: it takes the place of Power Tools' own `agent-usage` mod, so install one or the other.

```sh
rsync -a --exclude .DS_Store agent-usage/mods/agent-usage/ ~/.config/herdr-app/mods/agent-usage/
mkdir -p ~/.claude/statusline && cp agent-usage/statusline/cache-limits.mjs ~/.claude/statusline/
```

Then put `{"mod": "agent-usage", "props": {"role": "side"}}` in a sidebar block of your Herdr layout, and set `"statusLine": {"type": "command", "command": "node ~/.claude/statusline/cache-limits.mjs"}` in `~/.claude/settings.json`. Herdr reloads mods by itself.

## Tests

```sh
(cd agent-runs-monitor && python3 -m unittest discover -s tests)
node --test agent-usage/mods/agent-usage/*.test.mjs agent-usage/statusline/*.test.mjs
```

## License

`agent-runs-monitor/` is under the MIT license ([LICENSE](agent-runs-monitor/LICENSE)). `agent-usage/` is under the Apache License 2.0 ([LICENSE](agent-usage/LICENSE)); [NOTICE](agent-usage/NOTICE) says what it took from Herdr Power Tools and what was changed.
