# Shared by codex-run, agy-run, claude-run and agent-run under /bin/bash 3.2.
# A wrapper may set REGISTRY_EXTRA (a JSON object merged into the record) and
# RUN_STDIN (a file the agent reads on stdin instead of /dev/null).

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
  local kind=$1 mode=$2 sandbox=$3 review=$4 dir id lstart pgid p_host="" p_session="" extra=${REGISTRY_EXTRA:-}
  [ -n "$extra" ] || extra='{}'
  dir=${AGENT_RUNS_REGISTRY:-$HOME/.cache/agent-runs/_registry}/runs
  case "$dir" in /*) ;; *) dir="$PWD/$dir" ;; esac
  id="$kind-$(date +%Y%m%d-%H%M%S)-$$"
  registry_file="$dir/$id.json"
  registry_warned=0
  if [ -n "${CLAUDE_CODE_SESSION_ID:-}" ]; then
    p_host="claude"
    p_session="$CLAUDE_CODE_SESSION_ID"
  elif [ -n "${ANTIGRAVITY_CONVERSATION_ID:-}" ]; then
    p_host="agy"
    p_session="$ANTIGRAVITY_CONVERSATION_ID"
  elif [ -n "${CODEX_THREAD_ID:-}" ]; then
    p_host="codex"
    p_session="$CODEX_THREAD_ID"
  fi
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
    --arg parent_host "$p_host" --arg parent_session "$p_session" \
    --arg terminal "${HC_TERMINAL_ID:-}" --argjson extra "$extra" '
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
     state: "running", model: ($model | nullable), effort: ($effort | nullable),
     sandbox: ($sandbox | nullable),
     workdir: $workdir, run_dir: $run_dir, review_target: ($review | nullable),
     resume_of: ($resume | nullable), wrapper_pid: $pid, wrapper_lstart: $lstart,
     pgid: $pgid, child_pid: null, started_at: (now * 1000 | floor), ended_at: null,
     exit_code: null, signal: null, external_session: null, claude_session: ($session | nullable),
     claude_pid: ($parent | nullable | if . == null then null else tonumber end),
     parent_host: ($parent_host | nullable), parent_session: ($parent_session | nullable),
     hc_terminal: ($terminal | nullable)} + $extra' <<< "$PROMPT_BODY" || registry_file=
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

# Codex and agy events carry no times. A side process notes when each line
# of events.jsonl arrives, as "<byte offset where the line ends> <epoch ms>"
# in events.times; events.jsonl itself is left exactly as the agent wrote it.
# It also stops once the wrapper is gone (killed with KILL), not only on TERM:
# the wrapper passes its own PID, so a wrapper killed before the helper first
# looks still counts as gone.
run_stamp_start() {
  /usr/bin/perl -MTime::HiRes=time,sleep -e '
    my ($src, $dst, $parent) = @ARGV;
    my ($stop, $offset, $buf) = (0, 0, "");
    $SIG{TERM} = sub { $stop = 1 };
    open(my $in, "<", $src) or exit;
    open(my $out, ">", $dst) or exit;
    select((select($out), $| = 1)[0]);
    sub take {
      my $ms = int(time * 1000);
      $buf .= $_[0];
      while ((my $nl = index($buf, "\n")) >= 0) {
        $offset += $nl + 1;
        substr($buf, 0, $nl + 1, "");
        print $out "$offset $ms\n";
      }
    }
    while (1) {
      my $n = sysread($in, my $chunk, 65536);
      if ($n) { take($chunk); next }
      if ($stop || getppid() != $parent) {
        while (sysread($in, my $rest, 65536)) { take($rest) }
        last;
      }
      sleep 0.2;
    }' "$OUTDIR/events.jsonl" "$OUTDIR/events.times" "$$" &
  run_stamper=$!
}

run_stamp_stop() {
  [ -n "$run_stamper" ] || return 0
  kill -s TERM "$run_stamper" 2>/dev/null
  wait "$run_stamper" 2>/dev/null
  run_stamper=
}

run_check_signal() {
  [ -n "$run_signal" ] || return 0
  trap '' TERM INT HUP
  if [ -n "$run_child" ]; then wait "$run_child" 2>/dev/null; fi
  run_stamp_stop
  registry_end killed "$run_signal_rc" "$run_signal" "${SESSION:-}"
  exit "$run_signal_rc"
}

run_agent() {
  local rc=0
  run_signal= run_signal_pending=0 run_child= registry_child= run_stamper= SESSION=
  trap 'run_forward_signal TERM 143' TERM
  trap 'run_forward_signal INT 130' INT
  trap 'run_forward_signal HUP 129' HUP
  registry_start "$@"
  run_check_signal
  if cd "$WORKDIR"; then
    # Empty before either process opens it, so the stamper never reads a
    # previous run's events from a reused output directory.
    : > "$OUTDIR/events.jsonl"
    AGENT_RUNS_EXTERNAL=1 "${CMD[@]}" < "${RUN_STDIN:-/dev/null}" > "$OUTDIR/events.jsonl" 2> "$OUTDIR/stderr.log" &
    run_child=$!
    registry_child=$run_child
    run_stamp_start
    # A signal may have arrived between the running snapshot and the fork.
    if [ "$run_signal_pending" = 1 ]; then kill -s "$run_child_signal" "$run_child" 2>/dev/null; fi
    registry_write --argjson child "$run_child" '.child_pid = $child' "$registry_file"
    wait "$run_child" 2>/dev/null || rc=$?
    run_check_signal
    run_stamp_stop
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
