#!/bin/bash
# install.sh — 把 agent-runs-monitor 装到本机：软链包装脚本与 CLI，复制 Herdr mod，登记 Claude/Gemini/Codex hook。
# 用法: ./install.sh            安装（可重复执行）
#       ./install.sh --uninstall 卸载：去掉软链与 hook，恢复安装前的包装脚本
# 替换用的是软链改名，正在运行的包装脚本进程仍读它们打开的旧文件，不受影响。
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
SCRIPTS="$HOME/.claude/scripts"
BIN="$HOME/.local/bin"
MODS="${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods"
SETTINGS="$HOME/.claude/settings.json"
AGY_HOOKS="$HOME/.gemini/config/hooks.json"
CODEX_HOOKS_FILE="$HOME/.codex/hooks.json"
BACKUP="$SCRIPTS/.agent-runs-backup"
WRAPPERS=(codex-run agy-run claude-run agent-run)
# Claude Code hook：SessionStart 把会话对应到 Herdr 终端；子代理开始/结束时 ping 一下，面板立刻刷新。
CLAUDE_HOOKS=("SessionStart" "$BIN/agent-runs hook session-start"
              "SubagentStart" "$BIN/agent-runs hook ping"
              "SubagentStop" "$BIN/agent-runs hook ping")
# Codex CLI hook：SessionStart 把会话对应到 Herdr 终端；子代理结束时 ping 一下。
CODEX_HOOKS=("SessionStart" "$BIN/agent-runs hook codex-session-start"
             "SubagentStop" "$BIN/agent-runs hook ping")

# 早先版本装过 MCP 服务端（bin/agent-runs-mcp，install.sh --mcp），已移除：去掉指向它的软链，
# 以及它向 Claude / Gemini / Codex 登记的 agent-runs 服务。只删指向本项目的那一条，其他 MCP 配置不动。
remove_old_mcp() {
  local mcp="$BIN/agent-runs-mcp" file bak i target tmp
  local json_files=("$HOME/.claude.json" "$HOME/.gemini/config/mcp_config.json") json_baks=(claude-mcp.json agy-mcp.json)
  if [ "$(readlink "$mcp" 2>/dev/null)" = "$REPO/bin/agent-runs-mcp" ]; then
    rm "$mcp"
    echo "  删除软链 ${mcp}（MCP 服务端已移除）"
  fi
  for i in 0 1; do
    file=${json_files[i]} bak=${json_baks[i]}
    if jq -e --arg c "$mcp" '.mcpServers["agent-runs"].command == $c' "$file" > /dev/null 2>&1; then
      write_json "$file" 'del(.mcpServers["agent-runs"]) | if .mcpServers == {} then del(.mcpServers) else . end'
      echo "  去掉 $file 里的 agent-runs MCP 登记"
      # 文件是当初为登记新建的，删完又是空的：一并删掉
      if [ -e "$BACKUP/$bak.absent" ] && jq -e '. == {}' "$file" > /dev/null 2>&1; then rm -f "$file"; fi
    fi
    rm -f "$BACKUP/$bak" "$BACKUP/$bak.absent"
  done
  # Codex：安装器写的是一段带首尾标记的区块；只删完整且 command 仍指向旧服务的那段。
  file="$HOME/.codex/config.toml" bak=codex-config.toml
  if grep -q '^# BEGIN agent-runs-monitor MCP$' "$file" 2>/dev/null; then
    target="$(readlink -f "$file")"
    tmp="$target.agent-runs-tmp.$$"
    awk -v cmd="command = \"$mcp\"" '
      $0 == "# BEGIN agent-runs-monitor MCP" { block = $0 "\n"; ours = 0; open = 1; next }
      open { block = block $0 "\n"
             if ($0 == cmd) ours = 1
             if ($0 == "# END agent-runs-monitor MCP") { if (!ours) printf "%s", block; open = 0 }
             next }
      { print }
      END { if (open) printf "%s", block }' "$target" > "$tmp"
    if cmp -s "$tmp" "$target"; then
      rm -f "$tmp"
    else
      chmod 600 "$tmp"
      mv -f "$tmp" "$target"
      echo "  去掉 $file 里的 agent-runs MCP 登记"
      if [ -e "$BACKUP/$bak.absent" ] && ! grep -q '[^[:space:]]' "$file"; then rm -f "$file"; fi
    fi
  fi
  rm -f "$BACKUP/$bak" "$BACKUP/$bak.absent"
}

link() { # link <目标> <软链路径>
  local tmp="$2.agent-runs-tmp.$$"
  ln -s "$1" "$tmp"
  mv -fh "$tmp" "$2"  # -h: 目标是指向目录的软链时替换它，而不是移进目录
  echo "  $2 -> $1"
}

backup_slot() { # backup_slot <路径> <备份键> <本仓库目标>
  local dest=$1 key=$2 ours=$3
  if [ ! -e "$BACKUP/$key" ] && [ ! -e "$BACKUP/$key.link" ] && [ ! -e "$BACKUP/$key.absent" ]; then
    if [ "$(readlink "$dest" 2>/dev/null)" = "$ours" ]; then
      touch "$BACKUP/$key.absent"  # 早先版本装的软链：那时原本是普通文件才会留备份
    elif [ -L "$dest" ]; then
      readlink "$dest" > "$BACKUP/$key.link"
      echo "  记下原软链 $dest -> $(cat "$BACKUP/$key.link")"
    elif [ -f "$dest" ]; then
      cp -p "$dest" "$BACKUP/$key"
      echo "  备份 $dest -> $BACKUP/$key"
    else
      touch "$BACKUP/$key.absent"
    fi
  fi
}

restore_slot() { # restore_slot <路径> <备份键> <本仓库目标>
  local dest=$1 key=$2 ours=$3
  [ "$(readlink "$dest" 2>/dev/null)" = "$ours" ] || return 0
  if [ -f "$BACKUP/$key" ]; then
    cp -p "$BACKUP/$key" "$dest.agent-runs-tmp.$$"
    mv -f "$dest.agent-runs-tmp.$$" "$dest"
    echo "  恢复 $dest"
  elif [ -f "$BACKUP/$key.link" ]; then
    link "$(cat "$BACKUP/$key.link")" "$dest"
  elif [ -f "$BACKUP/$key.absent" ]; then
    rm "$dest"
    echo "  删除软链 ${dest}（安装前不存在）"
  fi
  rm -f "$BACKUP/$key" "$BACKUP/$key.link" "$BACKUP/$key.absent"
}

write_json() { # write_json <文件> <jq 参数...>，原子替换；是软链（dotfiles）时改它指向的文件
  local file=$1 target tmp
  shift
  target="$(readlink -f "$file")"
  tmp="$target.agent-runs-tmp.$$"
  jq "$@" "$target" > "$tmp"
  chmod 600 "$tmp"
  mv -f "$tmp" "$target"
}

install_hook_list() { # install_hook_list <json文件> <备份文件名> <event1> <cmd1> ...
  local file=$1 bak=$2 i event cmd
  shift 2
  local items=("$@")
  if [ ! -f "$file" ]; then
    mkdir -p "$(dirname "$file")"
    echo '{}' > "$file"
    chmod 600 "$file"
    [ -e "$BACKUP/$bak" ] || [ -e "$BACKUP/$bak.absent" ] || touch "$BACKUP/$bak.absent"
  fi
  for ((i = 0; i < ${#items[@]}; i += 2)); do
    event=${items[i]} cmd=${items[i + 1]}
    if jq -e --arg e "$event" --arg c "$cmd" '[.hooks[$e][]?.hooks[]?.command] | index($c)' "$file" > /dev/null; then
      echo "  ${event}：已登记"
    else
      [ -f "$BACKUP/$bak" ] || [ -e "$BACKUP/$bak.absent" ] || cp -p "$file" "$BACKUP/$bak"
      write_json "$file" --arg e "$event" --arg c "$cmd" \
        '.hooks[$e] = ((.hooks[$e] // []) + [{"hooks":[{"type":"command","command":$c}]}])'
      echo "  ${event}：已加入 ${file}"
    fi
  done
}

uninstall_hook_list() { # uninstall_hook_list <json文件> <备份文件名> <event1> <cmd1> ...
  local file=$1 bak=$2 i
  shift 2
  local items=("$@")
  [ -f "$file" ] || return 0
  for ((i = 0; i < ${#items[@]}; i += 2)); do
    write_json "$file" --arg e "${items[i]}" --arg c "${items[i + 1]}" \
      'if .hooks[$e] then .hooks[$e] |= ([.[] | .hooks |= map(select(.command != $c)) | select((.hooks | length) > 0)]) | if .hooks[$e] == [] then del(.hooks[$e]) else . end else . end | if .hooks == {} then del(.hooks) else . end'
  done
  if [ -e "$BACKUP/$bak.absent" ] && jq -e '. == {}' "$file" > /dev/null 2>&1; then
    rm -f "$file" "$BACKUP/$bak.absent"
  fi
}

install() {
  mkdir -p "$BACKUP" "$BIN" "$HOME/.cache/agent-runs/_registry/runs" "$HOME/.cache/agent-runs/_registry/sessions"
  echo "包装脚本："
  for s in "${WRAPPERS[@]}"; do
    backup_slot "$BIN/$s" "bin-$s" "$REPO/scripts/$s"
    link "$REPO/scripts/$s" "$BIN/$s"
    if [ -d "$HOME/.claude" ]; then
      mkdir -p "$SCRIPTS"
      backup_slot "$SCRIPTS/$s" "$s" "$REPO/scripts/$s"
      link "$REPO/scripts/$s" "$SCRIPTS/$s"
    fi
  done
  echo "CLI："
  link "$REPO/bin/agent-runs" "$BIN/agent-runs"
  remove_old_mcp
  echo "Herdr mod："
  if [ -d "$MODS" ]; then
    # Herdr 不识别软链的 mod 目录，所以复制文件；保存即热重载。
    [ -L "$MODS/agent-runs" ] && rm "$MODS/agent-runs"
    mkdir -p "$MODS/agent-runs"
    for f in mod.json main.js icon.svg; do
      cp "$REPO/mods/agent-runs/$f" "$MODS/agent-runs/$f.agent-runs-tmp.$$"
      mv -f "$MODS/agent-runs/$f.agent-runs-tmp.$$" "$MODS/agent-runs/$f"
    done
    printf '%s\n' "$(cd "$MODS" && pwd)" > "$BACKUP/herdr-mods.path"
    echo "  复制到 $MODS/agent-runs（新 mod 在 Herdr 下次启动时停靠到右侧；也可在命令面板搜“Agent 运行”）"
  else
    echo "  跳过：${MODS} 不存在（没装 Herdr）"
  fi
  echo "Claude Code hook："
  install_hook_list "$SETTINGS" "settings.json" "${CLAUDE_HOOKS[@]}"
  echo "  新开的 Claude 会话生效；已在运行的会话也会被面板发现（读 ~/.claude/sessions）"
  echo "Gemini（agy）hook："
  if [ -d "$HOME/.gemini" ]; then
    mkdir -p "$(dirname "$AGY_HOOKS")"
    if [ ! -f "$AGY_HOOKS" ]; then
      echo '{}' > "$AGY_HOOKS"
      chmod 600 "$AGY_HOOKS"
      [ -e "$BACKUP/agy-hooks.json" ] || [ -e "$BACKUP/agy-hooks.json.absent" ] || touch "$BACKUP/agy-hooks.json.absent"
    elif [ ! -f "$BACKUP/agy-hooks.json" ] && [ ! -e "$BACKUP/agy-hooks.json.absent" ]; then
      cp -p "$AGY_HOOKS" "$BACKUP/agy-hooks.json"
    fi
    write_json "$AGY_HOOKS" --arg ss "$BIN/agent-runs hook agy-session-start" --arg ping "$BIN/agent-runs hook agy-ping" \
      '.["agent-runs-monitor"] = {"SessionStart":[{"type":"command","command":$ss}],"PostToolUse":[{"matcher":"invoke_subagent|swarm","hooks":[{"type":"command","command":$ping}]}]}'
    echo "  SessionStart / PostToolUse：已写入 ${AGY_HOOKS}（新开的 agy 会话生效）"
  else
    echo "  跳过：~/.gemini 不存在"
  fi
  echo "Codex CLI hook："
  if [ -d "$HOME/.codex" ]; then
    install_hook_list "$CODEX_HOOKS_FILE" "codex-hooks.json" "${CODEX_HOOKS[@]}"
    echo "  新开的 Codex 会话生效（首次启用新增 hook 时 Codex 会提示信任确认）"
  else
    echo "  跳过：~/.codex 不存在"
  fi
}

uninstall() {
  echo "包装脚本："
  for s in "${WRAPPERS[@]}"; do
    restore_slot "$BIN/$s" "bin-$s" "$REPO/scripts/$s"
    restore_slot "$SCRIPTS/$s" "$s" "$REPO/scripts/$s"
  done
  if [ -L "$BIN/agent-runs" ]; then rm "$BIN/agent-runs"; echo "  删除软链 $BIN/agent-runs"; fi
  remove_old_mcp
  if [ -z "${HERDR_APP_HOME:-}" ] && [ -f "$BACKUP/herdr-mods.path" ]; then
    MODS="$(cat "$BACKUP/herdr-mods.path")"
  fi
  if [ -L "$MODS/agent-runs" ]; then
    rm "$MODS/agent-runs"
    echo "  删除软链 $MODS/agent-runs"
  elif [ -f "$MODS/agent-runs/mod.json" ]; then
    # 只删本 mod 的文件和 Herdr 为它生成的类型文件，目录里有别的东西就留下。
    rm -f "$MODS/agent-runs/"{mod.json,main.js,icon.svg,gpui-kit.d.ts,jsconfig.json}
    rmdir "$MODS/agent-runs" 2>/dev/null && echo "  删除 $MODS/agent-runs"
  fi
  rm -f "$BACKUP/herdr-mods.path"
  echo "Claude Code hook："
  uninstall_hook_list "$SETTINGS" "settings.json" "${CLAUDE_HOOKS[@]}"
  echo "Gemini（agy）hook："
  if [ -f "$AGY_HOOKS" ]; then
    write_json "$AGY_HOOKS" 'del(.["agent-runs-monitor"])'
    if [ -e "$BACKUP/agy-hooks.json.absent" ] && jq -e '. == {}' "$AGY_HOOKS" > /dev/null 2>&1; then
      rm -f "$AGY_HOOKS" "$BACKUP/agy-hooks.json.absent"
    fi
  fi
  echo "Codex CLI hook："
  uninstall_hook_list "$CODEX_HOOKS_FILE" "codex-hooks.json" "${CODEX_HOOKS[@]}"
  echo "  已移除（登记目录 ~/.cache/agent-runs/_registry 保留）"
}

case "${1:-}" in
  "") install ;;
  --uninstall) uninstall ;;
  *) echo "用法: $0 [--uninstall]" >&2; exit 2 ;;
esac
