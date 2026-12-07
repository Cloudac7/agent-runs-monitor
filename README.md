# herdr-agents

Herdr 里和 agent 相关的两部分，在一个仓库里维护。

| 目录 | 内容 |
|---|---|
| `agent-runs-monitor/` | 「Agent 运行」面板（`agent-runs` mod）、`codex-run` / `agy-run` / `agent-run` / `claude-run` 包装脚本和 `agent-runs` 命令。含原 GitHub 仓库 Cloudac7/agent-runs-monitor 的全部历史。 |
| `agent-usage/` | 「额度与用量」挂件（`agent-usage` mod，改自他人的 mod）和 Claude Code 状态栏脚本 `statusline/cache-limits.mjs`。 |

## 安装

```sh
# agent-runs-monitor：链接脚本、装 mod 和 hook，见其 README
agent-runs-monitor/install.sh

# agent-usage：Herdr 会热加载 mod；状态栏脚本由 ~/.claude/settings.json 的 statusLine 调用
rsync -a --exclude .DS_Store agent-usage/mods/agent-usage/ ~/.config/herdr-app/mods/agent-usage/
cp agent-usage/statusline/cache-limits.mjs ~/.claude/statusline/cache-limits.mjs
```

## 测试

```sh
(cd agent-runs-monitor && python3 -m unittest discover -s tests)
node --test agent-usage/mods/agent-usage/*.test.mjs agent-usage/statusline/*.test.mjs
```

## 同步回 GitHub 上的 agent-runs-monitor

这里不再直接推送原仓库。需要时，把子目录拆成一个分支再推送：

```sh
git subtree split --prefix=agent-runs-monitor -b agent-runs-monitor-split
```
