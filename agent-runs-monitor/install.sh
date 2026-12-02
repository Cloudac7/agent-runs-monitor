#!/bin/bash
# install.sh — 把 agent-runs-monitor 装到本机：软链包装脚本、CLI、Herdr mod，登记 Claude Code hook。
# 用法: ./install.sh            安装（可重复执行）
#       ./install.sh --uninstall 卸载：去掉软链与 hook，恢复安装前的包装脚本
# 替换用的是软链改名，正在运行的 codex-run / agy-run 进程仍读它们打开的旧文件，不受影响。
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
SCRIPTS="$HOME/.claude/scripts"
BIN="$HOME/.local/bin"
MODS="$HOME/.config/herdr-app/mods"
SETTINGS="$HOME/.claude/settings.json"
BACKUP="$SCRIPTS/.agent-runs-backup"
# 事件 和 命令：SessionStart 把会话对应到 Herdr 终端；子代理开始/结束时 ping 一下，面板立刻刷新。
HOOKS=("SessionStart" "$BIN/agent-runs hook session-start"
       "SubagentStart" "$BIN/agent-runs hook ping"
       "SubagentStop" "$BIN/agent-runs hook ping")

link() { # link <目标> <软链路径>
  local tmp="$2.agent-runs-tmp.$$"
  ln -s "$1" "$tmp"
  mv -fh "$tmp" "$2"  # -h: 目标是指向目录的软链时替换它，而不是移进目录
  echo "  $2 -> $1"
}

write_settings() { # 用 jq 过滤式改 settings.json，原子替换；是软链（dotfiles）时改它指向的文件
  local target tmp
  target="$(readlink -f "$SETTINGS")"
  tmp="$target.agent-runs-tmp.$$"
  jq "$@" "$target" > "$tmp"
  chmod 600 "$tmp"
  mv -f "$tmp" "$target"
}

install() {
  mkdir -p "$BACKUP" "$BIN" "$HOME/.cache/agent-runs/_registry/runs" "$HOME/.cache/agent-runs/_registry/sessions"
  echo "包装脚本："
  for s in codex-run agy-run; do
    # 第一次安装时记下原状：普通文件（复制一份）、软链（记目标）或不存在。
    if [ ! -e "$BACKUP/$s" ] && [ ! -e "$BACKUP/$s.link" ] && [ ! -e "$BACKUP/$s.absent" ]; then
      if [ "$(readlink "$SCRIPTS/$s" 2>/dev/null)" = "$REPO/scripts/$s" ]; then
        touch "$BACKUP/$s.absent"  # 早先版本装的软链：那时原本是普通文件才会留备份
      elif [ -L "$SCRIPTS/$s" ]; then
        readlink "$SCRIPTS/$s" > "$BACKUP/$s.link"
        echo "  记下原软链 $SCRIPTS/$s -> $(cat "$BACKUP/$s.link")"
      elif [ -f "$SCRIPTS/$s" ]; then
        cp -p "$SCRIPTS/$s" "$BACKUP/$s"
        echo "  备份 $SCRIPTS/$s -> $BACKUP/$s"
      else
        touch "$BACKUP/$s.absent"
      fi
    fi
    link "$REPO/scripts/$s" "$SCRIPTS/$s"
  done
  echo "CLI："
  link "$REPO/bin/agent-runs" "$BIN/agent-runs"
  echo "Herdr mod："
  if [ -d "$MODS" ]; then
    # Herdr 不识别软链的 mod 目录，所以复制文件；保存即热重载。
    [ -L "$MODS/agent-runs" ] && rm "$MODS/agent-runs"
    mkdir -p "$MODS/agent-runs"
    for f in mod.json main.js; do
      cp "$REPO/herdr/agent-runs/$f" "$MODS/agent-runs/$f.agent-runs-tmp.$$"
      mv -f "$MODS/agent-runs/$f.agent-runs-tmp.$$" "$MODS/agent-runs/$f"
    done
    echo "  复制到 $MODS/agent-runs（新 mod 在 Herdr 下次启动时停靠到右侧；也可在命令面板搜“Agent 运行”）"
  else
    echo "  跳过：${MODS} 不存在（没装 Herdr）"
  fi
  echo "Claude Code hook："
  if [ ! -f "$SETTINGS" ]; then
    echo '{}' > "$SETTINGS"
    chmod 600 "$SETTINGS"
  fi
  local i event cmd
  for ((i = 0; i < ${#HOOKS[@]}; i += 2)); do
    event=${HOOKS[i]} cmd=${HOOKS[i + 1]}
    if jq -e --arg e "$event" --arg c "$cmd" '[.hooks[$e][]?.hooks[]?.command] | index($c)' "$SETTINGS" > /dev/null; then
      echo "  ${event}：已登记"
    else
      [ -f "$BACKUP/settings.json" ] || cp -p "$SETTINGS" "$BACKUP/settings.json"
      write_settings --arg e "$event" --arg c "$cmd" '.hooks[$e] = ((.hooks[$e] // []) + [{"hooks":[{"type":"command","command":$c}]}])'
      echo "  ${event}：已加入 ${SETTINGS}"
    fi
  done
  echo "  新开的 Claude 会话生效；已在运行的会话也会被面板发现（读 ~/.claude/sessions）"
}

uninstall() {
  echo "包装脚本："
  for s in codex-run agy-run; do
    # 只动本仓库装上的软链，按安装前的原状恢复。
    [ "$(readlink "$SCRIPTS/$s" 2>/dev/null)" = "$REPO/scripts/$s" ] || continue
    if [ -f "$BACKUP/$s" ]; then
      cp -p "$BACKUP/$s" "$SCRIPTS/$s.agent-runs-tmp.$$"
      mv -f "$SCRIPTS/$s.agent-runs-tmp.$$" "$SCRIPTS/$s"
      echo "  恢复 $SCRIPTS/$s"
    elif [ -f "$BACKUP/$s.link" ]; then
      link "$(cat "$BACKUP/$s.link")" "$SCRIPTS/$s"
    elif [ -f "$BACKUP/$s.absent" ]; then
      rm "$SCRIPTS/$s"
      echo "  删除软链 ${SCRIPTS}/${s}（安装前不存在）"
    fi
    rm -f "$BACKUP/$s" "$BACKUP/$s.link" "$BACKUP/$s.absent"
  done
  if [ -L "$BIN/agent-runs" ]; then rm "$BIN/agent-runs"; echo "  删除软链 $BIN/agent-runs"; fi
  if [ -L "$MODS/agent-runs" ]; then
    rm "$MODS/agent-runs"
    echo "  删除软链 $MODS/agent-runs"
  elif [ -f "$MODS/agent-runs/mod.json" ]; then
    # 只删本 mod 的文件和 Herdr 为它生成的类型文件，目录里有别的东西就留下。
    rm -f "$MODS/agent-runs/"{mod.json,main.js,gpui-kit.d.ts,jsconfig.json}
    rmdir "$MODS/agent-runs" 2>/dev/null && echo "  删除 $MODS/agent-runs"
  fi
  echo "Claude Code hook："
  local i
  if [ -f "$SETTINGS" ]; then
    for ((i = 0; i < ${#HOOKS[@]}; i += 2)); do
      write_settings --arg e "${HOOKS[i]}" --arg c "${HOOKS[i + 1]}" 'if .hooks[$e] then .hooks[$e] |= ([.[] | .hooks |= map(select(.command != $c)) | select((.hooks | length) > 0)]) | if .hooks[$e] == [] then del(.hooks[$e]) else . end else . end | if .hooks == {} then del(.hooks) else . end'
    done
  fi
  echo "  已移除（登记目录 ~/.cache/agent-runs/_registry 保留）"
}

case "${1:-}" in
  "") install ;;
  --uninstall) uninstall ;;
  *) echo "用法: $0 [--uninstall]" >&2; exit 2 ;;
esac
