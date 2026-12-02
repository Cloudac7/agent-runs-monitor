#!/bin/bash
# install.sh — 把 agent-runs-monitor 装到本机：软链包装脚本、CLI、Herdr mod，登记 SessionStart hook。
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
HOOK_CMD="$BIN/agent-runs hook session-start"

link() { # link <目标> <软链路径>
  local tmp="$2.agent-runs-tmp.$$"
  ln -s "$1" "$tmp"
  mv -fh "$tmp" "$2"  # -h: 目标是指向目录的软链时替换它，而不是移进目录
  echo "  $2 -> $1"
}

write_settings() { # 用 jq 过滤式改 settings.json，原子替换
  local tmp="$SETTINGS.agent-runs-tmp.$$"
  jq "$@" "$SETTINGS" > "$tmp"
  chmod 600 "$tmp"
  mv -f "$tmp" "$SETTINGS"
}

install() {
  mkdir -p "$BACKUP" "$BIN" "$HOME/.cache/agent-runs/_registry/runs" "$HOME/.cache/agent-runs/_registry/sessions"
  echo "包装脚本："
  for s in codex-run agy-run; do
    if [ -f "$SCRIPTS/$s" ] && [ ! -L "$SCRIPTS/$s" ]; then
      cp -p "$SCRIPTS/$s" "$BACKUP/$s"
      echo "  备份 $SCRIPTS/$s -> $BACKUP/$s"
    fi
    link "$REPO/scripts/$s" "$SCRIPTS/$s"
  done
  echo "CLI："
  link "$REPO/bin/agent-runs" "$BIN/agent-runs"
  echo "Herdr mod："
  if [ -d "$MODS" ]; then
    link "$REPO/herdr/agent-runs" "$MODS/agent-runs"
  else
    echo "  跳过：${MODS} 不存在（没装 Herdr）"
  fi
  echo "SessionStart hook："
  if jq -e --arg c "$HOOK_CMD" '[.hooks.SessionStart[]?.hooks[]?.command] | index($c)' "$SETTINGS" > /dev/null; then
    echo "  已登记"
  else
    [ -f "$BACKUP/settings.json" ] || cp -p "$SETTINGS" "$BACKUP/settings.json"
    write_settings --arg c "$HOOK_CMD" '.hooks.SessionStart = ((.hooks.SessionStart // []) + [{"hooks":[{"type":"command","command":$c}]}])'
    echo "  已加入 ${SETTINGS}（新开的 Claude 会话生效）"
  fi
}

uninstall() {
  echo "包装脚本："
  for s in codex-run agy-run; do
    if [ -L "$SCRIPTS/$s" ] && [ -f "$BACKUP/$s" ]; then
      cp -p "$BACKUP/$s" "$SCRIPTS/$s.agent-runs-tmp.$$"
      mv -f "$SCRIPTS/$s.agent-runs-tmp.$$" "$SCRIPTS/$s"
      echo "  恢复 $SCRIPTS/$s"
    fi
  done
  for p in "$BIN/agent-runs" "$MODS/agent-runs"; do
    if [ -L "$p" ]; then rm "$p"; echo "  删除软链 $p"; fi
  done
  echo "SessionStart hook："
  write_settings --arg c "$HOOK_CMD" '.hooks.SessionStart |= ([.[]? | .hooks |= map(select(.command != $c)) | select((.hooks | length) > 0)])'
  echo "  已移除（登记目录 ~/.cache/agent-runs/_registry 保留）"
}

case "${1:-}" in
  "") install ;;
  --uninstall) uninstall ;;
  *) echo "用法: $0 [--uninstall]" >&2; exit 2 ;;
esac
