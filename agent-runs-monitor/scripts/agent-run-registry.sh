# Shared by codex-run and agy-run under /bin/bash 3.2.

registry_warn() {
  if [ "$registry_warned" = 0 ]; then
    printf 'agent-runs: registry 无法写入 %s\n' "$registry_file" >&2
    registry_warned=1
  fi
}

# All three snapshots atomically replace the same file.
registry_write() {
  [ -n "$registry_file" ] || return 0
  local tmp
  if tmp=$(mktemp "${registry_file}.XXXXXX") &&
     jq "$@" > "$tmp" && mv -f "$tmp" "$registry_file"; then
    return 0
  fi 2>/dev/null
  [ -z "$tmp" ] || rm -f "$tmp" 2>/dev/null
  registry_warn
  return 1
}

registry_start() {
  local kind=$1 mode=$2 sandbox=$3 review=$4 dir id lstart pgid
  dir=${AGENT_RUNS_REGISTRY:-$HOME/.cache/agent-runs/_registry}/runs
  case "$dir" in /*) ;; *) dir="$PWD/$dir" ;; esac
  id="$kind-$(date +%Y%m%d-%H%M%S)-$$"
  registry_file="$dir/$id.json"
  registry_warned=0
  if ! { mkdir -p "$dir" &&
         lstart=$(LC_ALL=C ps -o lstart= -p $$) &&
         pgid=$(ps -o pgid= -p $$); } 2>/dev/null; then
    registry_warn
    registry_file=
    return
  fi
  registry_write -Rs --arg id "$id" --arg kind "$kind" --arg mode "$mode" \
    --arg title "$TITLE" --arg review "$review" --arg sandbox "$sandbox" \
    --arg model "$MODEL" --arg effort "$EFFORT" --arg resume "$RESUME" \
    --arg workdir "$WORKDIR" --arg run_dir "$OUTDIR" --argjson pid "$$" \
    --arg lstart "$lstart" --argjson pgid "$pgid" \
    --arg session "${CLAUDE_CODE_SESSION_ID:-}" --arg parent "${CLAUDE_PID:-}" \
    --arg terminal "${HC_TERMINAL_ID:-}" '
    def nullable: if . == "" then null else . end;
    def trim: gsub("^\\s+|\\s+$"; "");
    def title:
      if ($title | trim) != "" then $title
      elif $review != "" then "审查 " + $review
      else split("\n") |
        (map(select(startswith("#")) | sub("^#+"; "") | trim | select(. != ""))[0]
         // map(trim | select(. != ""))[0] // "")
      end | .[:60];
    {schema: 1, run_id: $id, kind: $kind, mode: $mode, title: title,
     state: "running", model: $model, effort: $effort, sandbox: ($sandbox | nullable),
     workdir: $workdir, run_dir: $run_dir, review_target: ($review | nullable),
     resume_of: ($resume | nullable), wrapper_pid: $pid, wrapper_lstart: $lstart,
     pgid: $pgid, child_pid: null, started_at: (now * 1000 | floor), ended_at: null,
     exit_code: null, signal: null, external_session: null, claude_session: ($session | nullable),
     claude_pid: ($parent | nullable | if . == null then null else tonumber end),
     hc_terminal: ($terminal | nullable)}' <<< "$PROMPT_BODY" || registry_file=
}

# The child stays in the wrapper's process group, so a group-wide kill from
# Claude Code still reaches it. A non-interactive bash starts background
# children with SIGINT ignored, so INT is passed on as TERM.
run_forward_signal() {
  [ -z "$run_signal" ] || return 0
  run_signal=$1
  run_signal_rc=$2
  run_child_signal=$1
  [ "$1" = INT ] && run_child_signal=TERM
  if [ -n "$run_child" ]; then
    kill -s "$run_child_signal" "$run_child" 2>/dev/null
  else
    run_signal_pending=1
  fi
}

# The outcome is kept in the record because a later run may reuse (and
# overwrite) this run's output directory.
registry_end() {
  local final_bytes=0
  [ -f "$OUTDIR/final.md" ] && final_bytes=$(wc -c < "$OUTDIR/final.md" | tr -d ' ')
  registry_write --arg state "$1" --argjson rc "$2" --arg signal "$3" --arg session "$4" \
    --arg status "${5:-}" --argjson final "$final_bytes" --argjson child "${registry_child:-null}" '
    .state = $state | .ended_at = (now * 1000 | floor) | .exit_code = $rc | .child_pid = $child |
    .signal = ($signal | select(. != "") // null) |
    .external_session = ($session | select(. != "") // null) |
    .final_bytes = $final | .result_status = ($status | select(. != "") // null)' "$registry_file"
}

run_check_signal() {
  [ -n "$run_signal" ] || return 0
  trap '' TERM INT HUP
  if [ -n "$run_child" ]; then wait "$run_child" 2>/dev/null; fi
  registry_end killed "$run_signal_rc" "$run_signal" "${SESSION:-}"
  exit "$run_signal_rc"
}

run_agent() {
  local rc=0
  run_signal= run_signal_pending=0 run_child= registry_child= SESSION=
  trap 'run_forward_signal TERM 143' TERM
  trap 'run_forward_signal INT 130' INT
  trap 'run_forward_signal HUP 129' HUP
  registry_start "$@"
  run_check_signal
  if cd "$WORKDIR"; then
    "${CMD[@]}" < /dev/null > "$OUTDIR/events.jsonl" 2> "$OUTDIR/stderr.log" &
    run_child=$!
    registry_child=$run_child
    # A signal may have arrived between the running snapshot and the fork.
    if [ "$run_signal_pending" = 1 ]; then kill -s "$run_child_signal" "$run_child" 2>/dev/null; fi
    registry_write --argjson child "$run_child" '.child_pid = $child' "$registry_file"
    wait "$run_child" 2>/dev/null || rc=$?
    run_check_signal
    run_child=
  else
    rc=$?
  fi
  return "$rc"
}

registry_finish() {
  local state=done
  [ "$1" -eq 0 ] || state=failed
  registry_end "$state" "$1" "" "$2" "${3:-}"
  run_check_signal
  trap - TERM INT HUP
}
