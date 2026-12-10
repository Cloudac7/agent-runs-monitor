from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from unittest.mock import patch

from support import CLI, FIXTURES, LSTART, ROOT, RunCase


SUMMARY = set(("id kind source title subtype model effort state state_reason session terminal background "
               "started_at ended_at last_event_at steps current exit_code workdir run_dir paths "
               "resume_cmd terminal_resume_cmd").split())
DETAIL = SUMMARY | set(("sandbox mode external_session review_target resume_of tokens telemetry timeline "
                        "stderr_tail final_preview prompt_preview").split())
STEP = {"i", "kind", "text", "status", "duration_s", "at", "detail"}
DEAD_PID = 99999999


class CliTests(RunCase):
    def test_three_kinds_list_and_detail_contract(self):
        sid = "session-sample"
        session = self.session(sid)
        for kind in ("codex", "agy"):
            self.external(kind + "-sample", kind, hc_terminal="t1", claude_session=sid)
        transcript = self.agent(sid, "sample")
        result = self.data("ls")
        self.assertEqual(set(result), {"now", "thresholds", "sessions", "runs", "warnings"})
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["thresholds"], dict(quiet_after=180, stall_after=600, reconnect_stall=180))
        self.assertGreaterEqual(result["now"], self.now)
        self.assertEqual(result["sessions"], [dict(session_id=sid, host="claude", hc_terminal="t1", cwd=str(self.work),
                                                    project=self.work.name, alive=True, active=True,
                                                    started_at=session["started_at"], updated_at=session["updated_at"],
                                                    lineage=[],
                                                    terminal_resume_cmd="cd %s && claude --resume %s"
                                                    % (shlex.quote(str(self.work)), sid))])
        self.assertEqual({r["kind"] for r in result["runs"]}, {"codex", "agy", "claude"})
        for run in result["runs"]:
            kind = run["kind"]
            with self.subTest(kind=kind):
                self.assertEqual(set(run), SUMMARY)
                self.assertEqual(run["id"], kind + "-sample")
                self.assertEqual((run["state"], run["state_reason"], run["session"], run["terminal"]),
                                 ("done", None, sid, "t1"))
                self.assertTrue(run["background"])
                self.assertEqual(run["workdir"], str(self.work))
                detail = self.data("show", run["id"])
                self.assertEqual(set(detail), DETAIL)
                self.assertEqual({k: detail[k] for k in SUMMARY}, run)
                self.assertEqual(detail["stderr_tail"], "")
                self.assertTrue(all(set(s) == STEP for s in detail["timeline"]))
                self.assertEqual([s["i"] for s in detail["timeline"]], list(range(run["steps"])))
                if kind == "claude":
                    self.assertEqual(run["source"], "subagent")
                    self.assertIsNone(run["exit_code"])
                    self.assertEqual(run["run_dir"], str(transcript.parent))
                    self.assertEqual(run["paths"], dict(events=str(transcript), stderr=None, final=None, prompt=None))
                    self.assertEqual(run["started_at"], 1767254400123)
                    self.assertEqual((run["title"], run["subtype"], run["model"], run["effort"]),
                                     ("Inspect the sample", "Explore", "sample-model", None))
                    self.assertIsNone(run["resume_cmd"])
                    self.assertIsNone(run["terminal_resume_cmd"])
                    self.assertEqual(detail["final_preview"], "Sample result.\nSecond line.")
                    self.assertEqual(detail["prompt_preview"], "Inspect the sample.")
                else:
                    self.assertEqual(run["source"], "external")
                    directory = self.artifacts / run["id"]
                    self.assertEqual(run["paths"], {k: str(directory / p) for k, p in
                                     (("events", "events.jsonl"), ("prompt", "prompt.md"),
                                      ("stderr", "stderr.log"), ("final", "final.md"))})
                    self.assertEqual(run["exit_code"], 0)
                    token = "thread-sample" if kind == "codex" else "conversation-sample"
                    self.assertEqual(detail["external_session"], token)
                    self.assertEqual(shlex.split(run["resume_cmd"]),
                                     [kind + "-run", "-C", str(self.work), "-r", token, "..."])
                    expected_term = ("cd %s && codex resume --no-daemon %s" if kind == "codex"
                                     else "cd %s && agy --resume %s") % (shlex.quote(str(self.work)), token)
                    self.assertEqual(run["terminal_resume_cmd"], expected_term)
                    self.assertEqual(detail["final_preview"], "Sample result.")
                    self.assertIsNone(detail["prompt_preview"])

    def test_codex_pairs_items_and_accumulates_turn_usage(self):
        record = self.external("codex-sample")
        detail = self.data("show", record["run_id"])
        steps = detail["timeline"]
        self.assertEqual(detail["steps"], 5)
        self.assertEqual([s["kind"] for s in steps], ["command", "reasoning", "command", "other", "message"])
        self.assertEqual((steps[0]["text"], steps[0]["status"], steps[0]["detail"]),
                         ("echo sample", "ok", "退出码 0"))
        self.assertEqual((steps[2]["text"], steps[2]["status"], steps[2]["detail"]),
                         ("exit 2", "error", "退出码 2"))
        self.assertEqual(steps[3]["text"], "file_change")
        self.assertEqual(detail["tokens"], dict(input=30, output=11, cached=10, reasoning=3))
        self.assertEqual(detail["current"], dict(kind="message", text="Sample result. Second line."))
        limited = self.data("show", record["run_id"], "--events", "2")
        self.assertEqual(limited["timeline"], steps[-2:])
        self.assertEqual(limited["steps"], 5)
        self.assertEqual(self.data("show", record["run_id"], "--events", "0")["timeline"], [])

    def test_agy_updates_replace_step_and_merge_text_deltas(self):
        self.external("agy-sample", "agy")
        detail = self.data("show", "agy-sample")
        self.assertEqual((detail["model"], detail["steps"]), ("gemini-sample", 5))
        self.assertEqual(detail["tokens"], dict(input=23, output=8, cached=9, reasoning=3))
        steps = detail["timeline"]
        self.assertEqual(steps[0]["text"], "收到任务")
        self.assertEqual((steps[1]["kind"], steps[1]["text"], steps[1]["status"], steps[1]["duration_s"]),
                         ("tool", "view_file sample.txt", "ok", 0.25))
        self.assertEqual((steps[2]["text"], steps[2]["status"]), ("search example", "error"))
        self.assertEqual((steps[-1]["kind"], steps[-1]["text"], steps[-1]["status"]),
                         ("message", "Sample result.", "ok"))
        events = self.artifacts / "agy-sample/events.jsonl"
        events.write_text('{"event":"step_update","step_update":{"step_index":8,"step_type":"tool",'
                          '"state":"DONE","tool_name":"list","tool_info":{"parameters":"examples"}}}\n'
                          '{"event":"step_update","step_update":{"step_index":9,"step_type":"tool",'
                          '"state":"ACTIVE","tool_name":"inspect","tool_info":"sample.txt"}}\n')
        detail = self.data("show", "agy-sample")
        self.assertEqual(detail["timeline"][0]["text"], "list examples")
        self.assertEqual((detail["steps"], detail["timeline"][-1]["i"], detail["timeline"][-1]["status"]),
                         (10, 9, "running"))
        self.assertIsNone(detail["tokens"])

    def test_claude_pairs_tool_results_and_uses_only_conversation_records(self):
        events = self.agent("unregistered", "sample", finished=False, requestShape="foreground", model=None)
        detail = self.data("show", "claude-sample")
        self.assertEqual((detail["session"], detail["terminal"], detail["workdir"]),
                         ("unregistered", None, None))
        self.assertFalse(detail["background"])
        self.assertIsNone(detail["model"])
        self.assertIsNone(detail["final_preview"])
        self.assertEqual(detail["tokens"], dict(input=19, output=7, cached=7, reasoning=0))
        steps = detail["timeline"]
        self.assertEqual(detail["steps"], 3)
        self.assertEqual([(s["text"], s["status"]) for s in steps[:2]],
                         [("Read sample.txt", "error"), ("Bash Print sample", "ok")])
        self.assertEqual(steps[0]["at"], 1767254401500)
        cases = [("Bash", {"command": "echo sample"}, "echo sample"),
                 ("Write", {"file_path": "a.md"}, "a.md"), ("Edit", {"file_path": "b.md"}, "b.md"),
                 ("Grep", {"pattern": "alpha"}, "alpha"), ("Glob", {"pattern": "*.md"}, "*.md"),
                 ("Inspect", {"count": 5, "query": "beta"}, "beta")]
        with events.open("a") as stream:
            for name, params, _ in cases:
                block = dict(type="tool_use", id=name, name=name, input=params)
                print(json.dumps(dict(type="assistant", message=dict(content=[block]))), file=stream)
        timeline = self.data("show", "claude-sample", "--events", "6")["timeline"]
        self.assertEqual([s["text"] for s in timeline], [name + " " + text for name, _, text in cases])
        self.assertTrue(all(s["status"] == "running" for s in timeline))

    def test_step_times_from_events_times(self):
        record = self.external("timed", fixture="codex.jsonl")
        events = Path(record["run_dir"]) / "events.jsonl"
        filler = (json.dumps(dict(type="noise", text="x" * 1000)) + "\n").encode()
        for prefix in (b"", filler * 300):
            events.write_bytes(prefix + (FIXTURES / "codex.jsonl").read_bytes())
            lines = events.read_bytes().splitlines(keepends=True)
            times, end = [], 0
            for i, line in enumerate(lines):
                end += len(line)
                times.append("%d %d" % (end, 1_000_000 + 1000 * i))
            (events.parent / "events.times").write_text("\n".join(times) + "\n")
            started = {}
            for i, line in enumerate(lines):
                event = json.loads(line)
                if event.get("type") == "item.started":
                    started[event["item"]["id"]] = i
                if event.get("type") == "item.completed" and event["item"]["id"] in started:
                    item, first, last = event["item"]["id"], started[event["item"]["id"]], i
            detail = self.data("show", "timed")
            ok = [s for s in detail["timeline"] if s["at"] == 1_000_000 + 1000 * first]
            self.assertEqual(len(ok), 1, detail["timeline"])
            self.assertEqual(ok[0]["duration_s"], (last - first) * 1.0)

    def test_claude_final_report_from_subagent_handback(self):
        events = self.agent("unregistered", "handback")
        with events.open("a") as stream:
            block = dict(type="tool_use", id="hb", name="SubagentHandback", input=dict(message="Report body."))
            print(json.dumps(dict(type="assistant", message=dict(content=[block]))), file=stream)
            result = dict(type="tool_result", tool_use_id="hb", content="delivered")
            print(json.dumps(dict(type="user", message=dict(content=[result]))), file=stream)
        detail = self.data("show", "claude-handback")
        self.assertEqual(detail["final_preview"], "Report body.")
        last = detail["timeline"][-1]
        self.assertEqual((last["kind"], last["text"], last["status"]), ("message", "Report body.", "ok"))

    def test_claude_usage_counted_once_per_message(self):
        events = self.agent("unregistered", "usage")
        before = self.data("show", "claude-usage")["tokens"]
        usage = dict(input_tokens=100, output_tokens=10, cache_read_input_tokens=50)
        with events.open("a") as stream:
            for block in (dict(type="thinking", thinking="..."), dict(type="text", text="Done.")):
                message = dict(id="msg_same", content=[block], usage=usage)
                print(json.dumps(dict(type="assistant", message=message)), file=stream)
        after = self.data("show", "claude-usage")["tokens"]
        self.assertEqual((after["input"] - before["input"], after["output"] - before["output"],
                          after["cached"] - before["cached"]), (100, 10, 50))

    def test_malformed_event_marks_only_that_run(self):
        self.external("broken", fixture="codex.jsonl")
        self.external("fine", fixture="codex.jsonl")
        events = self.artifacts / "broken" / "events.jsonl"
        with events.open("a") as stream:
            print(json.dumps(dict(type="item.completed", item=dict(id="x"))), file=stream)
        runs = {r["id"]: r for r in self.data("ls")["runs"]}
        self.assertEqual(runs["broken"]["current"]["kind"], "error")
        self.assertIn("事件解析失败", runs["broken"]["current"]["text"])
        self.assertIsNone(runs["broken"]["steps"])
        self.assertNotEqual(runs["fine"]["current"]["kind"], "error")

    def test_running_claude_code_session_without_hook_is_found_with_its_terminal(self):
        local = time.mktime(time.strptime(LSTART, "%a %b %d %H:%M:%S %Y"))
        sessions = self.config / "sessions"
        sessions.mkdir(parents=True)
        (sessions / ("%d.json" % os.getpid())).write_text(json.dumps(dict(
            pid=os.getpid(), sessionId="native", cwd="sample", startedAt=self.now - 1000,
            procStart=time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(local)))))
        self.agent("native", "live", finished=False)
        for args in ((), ("--terminal", "t9")):
            data = self.data("ls", *args)
            run, = [r for r in data["runs"] if r["id"] == "claude-live"]
            self.assertEqual((run["terminal"], run["state"]), ("t9", "running"))
            group, = [g for g in data["sessions"] if g["session_id"] == "native"]
            self.assertTrue(group["alive"])

    def test_sessions_carry_where_they_came_from_by_clear_and_branch(self):
        # One Claude Code process: startup, /clear, /branch. Each session's runs stay its own;
        # the listing says what each came from, nearest first, and when its successor began.
        t1, t2, t3 = self.now - 9000, self.now - 6000, self.now - 3000
        self.session("first", started_at=t1, updated_at=t1)
        self.session("cleared", started_at=t2, updated_at=t2, source="clear",
                     parent_session="first", parent_via="clear")
        self.session("branched", started_at=t3, updated_at=t3, source="fork",
                     parent_session="cleared", parent_via="fork")
        # Links that loop, or lead to a session no longer registered, end the chain.
        self.session("loop-a", "t7", parent_session="loop-b", parent_via="clear")
        self.session("loop-b", "t7", parent_session="loop-a", parent_via="clear")
        self.session("orphan", "t8", parent_session="gone", parent_via="fork")
        for sid in ("first", "cleared", "loop-a", "orphan"):
            self.agent(sid, "in-" + sid)
        groups = {g["session_id"]: g for g in self.data("ls")["sessions"]}
        qwork = shlex.quote(str(self.work))
        self.assertEqual(groups["branched"]["lineage"], [
            dict(session_id="cleared", via="fork", until=t3,
                 terminal_resume_cmd="cd %s && claude --resume cleared" % qwork),
            dict(session_id="first", via="clear", until=t2,
                 terminal_resume_cmd="cd %s && claude --resume first" % qwork)])
        self.assertEqual(groups["cleared"]["lineage"], [
            dict(session_id="first", via="clear", until=t2,
                 terminal_resume_cmd="cd %s && claude --resume first" % qwork)])
        self.assertEqual(groups["first"]["lineage"], [])
        self.assertEqual([(g["active"], g["alive"]) for g in (groups["branched"], groups["cleared"], groups["first"])],
                         [(True, True), (False, False), (False, False)])
        self.assertEqual([link["session_id"] for link in groups["loop-a"]["lineage"]], ["loop-b"])
        self.assertEqual(groups["orphan"]["lineage"], [
            dict(session_id="gone", via="fork", until=self.now - 4000,
                 terminal_resume_cmd="cd %s && claude --resume gone" % qwork)])

    def test_current_session_is_the_one_claude_code_names_for_its_process(self):
        # Claude Code's own file says which session the process is in, whatever the
        # registry's timestamps say (a hook that failed or ran late).
        local = time.mktime(time.strptime(LSTART, "%a %b %d %H:%M:%S %Y"))
        sessions = self.config / "sessions"
        sessions.mkdir(parents=True)
        (sessions / ("%d.json" % os.getpid())).write_text(json.dumps(dict(
            pid=os.getpid(), sessionId="named", cwd=str(self.work), startedAt=self.now - 5000,
            procStart=time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(local)))))
        self.session("named", updated_at=self.now - 5000)
        self.session("newer", updated_at=self.now)
        groups = {g["session_id"]: g for g in self.data("ls")["sessions"]}
        self.assertEqual((groups["named"]["active"], groups["named"]["alive"]), (True, True))
        self.assertNotIn("newer", groups)  # neither active nor with runs
        # A file being rewritten, or one of another process, changes nothing.
        (sessions / ("%d.json" % os.getpid())).write_text("{")
        (sessions / "1.json").write_text(json.dumps(dict(pid=1, sessionId="named", procStart="Thu Jan  1 00:00:00 1970",
                                                         cwd="/", startedAt=0)))
        groups = {g["session_id"]: g for g in self.data("ls")["sessions"]}
        self.assertEqual(set(groups), {"newer"})

    def test_a_session_resumed_where_the_hook_missed_it_follows_claude_code(self):
        # The registry still names an exited process for "moved"; Claude Code's own file
        # says this process is in it now.
        local = time.mktime(time.strptime(LSTART, "%a %b %d %H:%M:%S %Y"))
        sessions = self.config / "sessions"
        sessions.mkdir(parents=True)
        (sessions / ("%d.json" % os.getpid())).write_text(json.dumps(dict(
            pid=os.getpid(), sessionId="moved", cwd=str(self.work), startedAt=self.now - 5000,
            procStart=time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(local)))))
        self.session("moved", "t3", claude_pid=999999, claude_lstart="Thu Jan  1 00:00:00 1970",
                     updated_at=self.now - 5000)
        self.session("left", "t9", updated_at=self.now)  # the process's own terminal (its HC_TERMINAL_ID)
        groups = {g["session_id"]: g for g in self.data("ls")["sessions"]}
        self.assertEqual((groups["moved"]["active"], groups["moved"]["hc_terminal"]), (True, "t9"))
        self.assertNotIn("left", groups)

    def hold_presence(self, cid):
        """An agy process with presence/<cid>.lock open and flocked, as agy keeps a
        conversation's lock while it is open in it."""
        exe = self.base / "procs/agy"
        if not exe.exists():
            exe.parent.mkdir()
            exe.symlink_to("/bin/sleep")
        lock = self.agy_home / "presence" / (cid + ".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock, os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            proc = subprocess.Popen([str(exe), "30"], pass_fds=(fd,))
        finally:
            os.close(fd)
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        return proc

    def test_an_agy_session_resumed_without_the_hook_follows_its_presence_lock(self):
        # agy runs no SessionStart on `agy --conversation <id>`: the registry keeps the
        # exited process that started the conversation, in t3 (its pid since reused).
        for cid in ("resumed", "wrapped", "closed", "foreign"):
            self.put("sessions", cid, dict(schema=1, host="agy", session_id=cid, cwd=str(self.work),
                                           pid=os.getpid(), lstart="Thu Jan  1 00:00:00 1970", hc_terminal="t3",
                                           started_at=self.now - 9000, updated_at=self.now - 9000))
            self.external("run-" + cid, "agy", parent_host="agy", parent_session=cid)
        self.hold_presence("resumed")  # reopened in an agy process of its own terminal (t9)
        wrapped = self.hold_presence("wrapped")  # resumed by agy-run: a run, not the session
        (self.agy_home / "presence/closed.lock").touch()
        fd = os.open(self.agy_home / "presence/foreign.lock", os.O_CREAT | os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)  # held, but by no agy process
        listing = self.invoke([sys.executable, str(CLI), "ls", "--json"],
                              env=dict(TEST_PS_EXTERNAL=str(wrapped.pid)))
        self.assertEqual(listing.returncode, 0, listing.stderr)
        listing = json.loads(listing.stdout)
        sessions = {s["session_id"]: (s["alive"], s["active"], s["hc_terminal"]) for s in listing["sessions"]}
        self.assertEqual(sessions, {"resumed": (True, True, "t9"), "wrapped": (False, False, "t3"),
                                    "closed": (False, False, "t3"), "foreign": (False, False, "t3")})
        self.assertEqual({r["id"]: r["terminal"] for r in listing["runs"]},
                         {"run-resumed": "t9", "run-wrapped": "t3", "run-closed": "t3", "run-foreign": "t3"})

    def test_a_zombie_host_process_is_not_alive(self):
        # Codex's app-server daemon does not reap the app-server it started, which may host
        # the hook: an exited process that keeps its pid and start time must not keep the
        # session alive and active in its terminal.
        zombie = subprocess.Popen(["/usr/bin/true"])
        self.addCleanup(zombie.wait)
        for _ in range(100):
            state = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(zombie.pid)],
                                   stdout=subprocess.PIPE, text=True).stdout.strip()
            if state.startswith("Z"):
                break
            time.sleep(0.02)
        self.assertTrue(state.startswith("Z"), state)
        self.put("sessions", "gone", dict(schema=1, host="codex", session_id="gone", cwd=str(self.work),
                                          source="startup", pid=zombie.pid, lstart=LSTART, hc_terminal="t5",
                                          started_at=self.now - 4000, updated_at=self.now))
        self.session("here", "t6")
        listed = {s["session_id"]: (s["alive"], s["active"]) for s in self.data("ls")["sessions"]}
        self.assertEqual(listed, {"here": (True, True)})  # sessions without runs are listed only while active

    def test_hook_ping_touches_the_registry(self):
        result = self.cli("hook", "ping", stdin="{}")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertTrue((self.registry / "claude.ping").exists())

    def test_reused_output_directory_belongs_to_the_latest_run(self):
        first = self.external("first", started_at=self.now - 5000, ended_at=self.now - 4000)
        self.put("runs", "retry", dict(first, run_id="retry", started_at=self.now - 3000,
                                       state="failed", exit_code=1))
        runs = {r["id"]: r for r in self.data("ls")["runs"]}
        self.assertEqual((runs["retry"]["state"], runs["retry"]["state_reason"]), ("failed", "退出码 1"))
        self.assertEqual((runs["first"]["state"], runs["first"]["state_reason"]),
                         ("done", "运行目录已被后续运行复用"))
        self.assertIsNone(runs["first"]["paths"]["final"])
        detail = self.data("show", "first")
        self.assertEqual((detail["timeline"], detail["final_preview"]), ([], None))

    def test_reused_directory_keeps_recorded_outcome_resume_and_physical_path(self):
        first = self.external("agy-first", kind="agy", started_at=self.now - 5000,
                              ended_at=self.now - 4000, final_bytes=0, result_status="SUCCESS",
                              external_session="conversation-first")
        alias = self.base / "alias"
        alias.symlink_to(first["run_dir"])
        self.put("runs", "agy-retry", dict(first, run_id="agy-retry", run_dir=str(alias),
                                           started_at=self.now - 3000, final_bytes=14))
        runs = {r["id"]: r for r in self.data("ls")["runs"]}
        self.assertEqual(runs["agy-first"]["state"], "failed")
        self.assertEqual(runs["agy-first"]["state_reason"], "没有最终答复；运行目录已被后续运行复用")
        self.assertIn("conversation-first", runs["agy-first"]["resume_cmd"])
        self.assertEqual(runs["agy-retry"]["state"], "done")

    def test_recorded_agy_status_decides_when_the_result_line_is_out_of_reach(self):
        record = self.external("agy-failed", kind="agy", result_status="FAILURE", final_bytes=14)
        events = Path(record["run_dir"]) / "events.jsonl"
        events.write_text(events.read_text().replace('"SUCCESS"', '"FAILURE"').replace(
            '"response":"Sample result."', '"response":"%s"' % ("z" * 300_000)))
        run, = [r for r in self.data("ls")["runs"] if r["id"] == "agy-failed"]
        self.assertEqual((run["state"], run["state_reason"]), ("failed", "结果状态 FAILURE"))

    def test_long_logs_keep_session_id_and_agy_result(self):
        for kind, fixture in (("codex", "codex.jsonl"), ("agy", "agy.jsonl")):
            record = self.external(kind + "-long", kind=kind, fixture=fixture,
                                   state="running", ended_at=None, exit_code=None)
            events = Path(record["run_dir"]) / "events.jsonl"
            session = self.data("show", kind + "-long")["external_session"]
            self.assertIsNotNone(session)
            lines = events.read_text().splitlines(True)
            filler = json.dumps(dict(type="noise", text="x" * 1000)) + "\n"
            events.write_text(lines[0] + filler * 300 + "".join(lines[1:]))
            run, = [r for r in self.data("ls")["runs"] if r["id"] == kind + "-long"]
            self.assertIn(shlex.quote(session), run["resume_cmd"])
        record = self.external("agy-big", kind="agy", fixture="agy.jsonl")
        events = Path(record["run_dir"]) / "events.jsonl"
        lines = events.read_text().splitlines(True)
        result = json.loads(lines[-1])
        self.assertEqual(result["event"], "result")
        result["result"]["response"] = "y" * 300_000
        events.write_text("".join(lines[:-1]) + json.dumps(result) + "\n")
        run, = [r for r in self.data("ls")["runs"] if r["id"] == "agy-big"]
        self.assertEqual(run["state"], "done")

    def test_external_states_liveness_mtime_and_one_ps_call(self):
        states = {}
        for ident, age in (("active", 0), ("quiet", 240), ("stale", 660),
                           ("retry", 1), ("stuck-retry", 300), ("retry-cleared", 1),
                           ("stderr-active", 660), ("dead", 0), ("reused", 0)):
            changes = dict(state="running", exit_code=None, ended_at=None)
            if ident == "dead":
                changes["wrapper_pid"] = DEAD_PID
            if ident == "reused":
                changes["wrapper_lstart"] = "Wed Dec  2 11:11:11 2026"
            rec = self.external(ident, **changes)
            directory = Path(rec["run_dir"])
            events = directory / "events.jsonl"
            if ident in ("retry", "stuck-retry", "retry-cleared"):
                events.write_text('{"type":"error","message":"Reconnecting... 3/5"}\n')
                if ident == "retry-cleared":
                    with events.open("a") as stream:
                        stream.write('{"type":"turn.started"}\n')
            self.age(events, age)
            if ident in ("stderr-active", "stuck-retry"):
                (directory / "stderr.log").write_text("Receiving events.")
        self.external("failed", state="failed", exit_code=8)
        self.external("killed", state="killed", exit_code=143, signal="TERM")
        self.external("done")
        self.external("empty-final")
        (self.artifacts / "empty-final/final.md").write_bytes(b"")
        self.external("nonzero-done", exit_code=2)
        self.external("turn-failed", fixture="codex-failed.jsonl")
        self.external("agy-failed", "agy")
        agy = self.artifacts / "agy-failed/events.jsonl"
        agy.write_bytes(agy.read_bytes().replace(b'"SUCCESS"', b'"FAILURE"'))
        self.session("live")
        calls = self.base / "ps-calls"
        result = self.cli("ls", "--json", env={"TEST_PS_LOG": str(calls)})
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)["runs"]
        states.update((r["id"], (r["state"], r["state_reason"])) for r in rows)
        self.assertEqual(states, {
            "active": ("running", None), "quiet": ("quiet", "4 分钟无新事件"),
            "stale": ("stalled", "11 分钟无新事件"), "retry": ("reconnecting", "第 3/5 次重连"),
            "stuck-retry": ("stalled", "重连超过 5 分钟"), "retry-cleared": ("running", None),
            "stderr-active": ("running", None), "dead": ("orphaned", "进程异常退出，未正常结束"),
            "reused": ("orphaned", "进程异常退出，未正常结束"), "failed": ("failed", "退出码 8"),
            "killed": ("killed", "收到 SIGTERM"), "done": ("done", None),
            "empty-final": ("failed", "没有最终答复"), "nonzero-done": ("failed", "退出码 2"),
            "turn-failed": ("failed", "Connection closed."), "agy-failed": ("failed", "结果状态 FAILURE")})
        self.assertEqual(calls.read_text().splitlines(), ["pid=,stat=,lstart= %d,%d" % (os.getpid(), DEAD_PID)])
        detail = self.data("show", "turn-failed")
        self.assertEqual([s["kind"] for s in detail["timeline"]], ["error", "error", "other", "error"])
        changed = self.data("ls", "--quiet-after", "30", "--stall-after", "90", "--reconnect-stall", "500")
        self.assertEqual(changed["thresholds"], dict(quiet_after=30, stall_after=90, reconnect_stall=500))
        self.assertEqual({r["id"]: r["state"] for r in changed["runs"]}["stuck-retry"], "reconnecting")

    def test_claude_states_discovery_and_recent_unregistered_transcript(self):
        self.session("live")
        self.session("dead", terminal="t2", claude_pid=DEAD_PID)
        self.session("reused", claude_lstart="different")
        self.agent("live", "done")
        self.agent("live", "active", finished=False)
        self.agent("live", "quiet", finished=False, age=300)
        self.agent("live", "stale", finished=False, age=720)
        self.agent("dead", "lost", finished=False)
        self.agent("reused", "reused-child", finished=False)
        recent = self.agent("unregistered", "found", finished=False)
        self.age(recent.with_suffix(".meta.json"), 200000)
        self.agent("unregistered", "found-quiet", finished=False, age=250)
        self.agent("unregistered", "found-lost", finished=False, age=650)
        self.agent("unregistered", "old", age=200000)
        listing = self.data("ls")
        states = {r["id"][7:]: r["state"] for r in listing["runs"]}
        self.assertEqual(states, {"done": "done", "active": "running", "quiet": "quiet", "stale": "stalled",
                                  "lost": "orphaned", "reused-child": "orphaned", "found": "running",
                                  "found-quiet": "quiet", "found-lost": "orphaned"})
        self.assertEqual({s["session_id"]: s["alive"] for s in listing["sessions"]},
                         {"live": True, "dead": False, "reused": False})
        terminal = self.data("ls", "--terminal", "t2")
        self.assertEqual([r["id"] for r in terminal["runs"]], ["claude-lost"])
        self.assertEqual(terminal["runs"][0]["state_reason"], "所属会话已结束，子代理未完成")
        self.assertEqual(self.data("show", "claude-old")["state"], "done")

    def test_filters_recent_time_sorting_and_session_groups(self):
        sid = "session-a"
        self.session(sid, "t1")
        self.session("session-b", "t2")
        self.session("empty-session")
        for ident, age, state, terminal, session in (
                ("live-old", 8*86400, "running", "t1", sid), ("live-new", 100, "running", "t1", sid),
                ("done-new", 100, "done", "t1", sid), ("done-day", 23*3600, "done", "t2", "session-b"),
                ("done-week", 6*86400, "done", "t2", "session-b"), ("done-old", 8*86400, "done", "t1", sid)):
            stamp = self.now-age*1000
            self.external(ident, state=state, started_at=stamp-1000, ended_at=stamp if state=="done" else None,
                          exit_code=0 if state=="done" else None, hc_terminal=terminal, claude_session=session)
            self.age(self.artifacts / ident / "events.jsonl", age)
        self.external("recent-event", started_at=self.now-9*86400000, ended_at=self.now-20000)
        self.external("recent-start", started_at=self.now-20000, ended_at=self.now-10000)
        self.age(self.artifacts / "recent-start/events.jsonl", 8*86400)
        def ids(*args):
            return [r["id"] for r in self.data("ls", *args)["runs"]]
        self.assertEqual(ids(), ["live-old", "live-new", "recent-start", "recent-event", "done-new", "done-day"])
        self.assertEqual(ids("--since", "30m"), ids()[:-1])
        self.assertEqual(ids("--since", "7d"), ids() + ["done-week"])
        self.assertEqual(ids("--all"), ids("--since", "7d") + ["done-old"])
        self.assertEqual(ids("--terminal", "t1"), ["live-old", "live-new", "done-new"])
        group = self.data("ls", "--all", "--session", "session-b")
        self.assertEqual([s["session_id"] for s in group["sessions"]], ["session-b"])
        self.assertEqual([r["id"] for r in group["runs"]], ["done-day", "done-week"])
        self.assertEqual(ids("--terminal", "t1", "--session", "session-b"), [])
        self.assertNotEqual(self.cli("ls", "--all", "--since", "7d").returncode, 0)

    def test_runs_follow_their_session_to_its_current_terminal(self):
        self.session("moved", "t5")
        self.external("from-session", hc_terminal="t1", claude_session="moved")
        self.external("from-shell", hc_terminal="t1", claude_session=None)
        self.external("unknown-session", hc_terminal="t1", claude_session="gone")
        terminals = {r["id"]: r["terminal"] for r in self.data("ls")["runs"]}
        self.assertEqual(terminals, {"from-session": "t5", "from-shell": "t1", "unknown-session": "t1"})
        self.assertEqual([r["id"] for r in self.data("ls", "--terminal", "t5")["runs"]], ["from-session"])
        self.assertEqual(self.data("show", "from-session")["terminal"], "t5")

    def test_missing_partial_and_length_limited_outputs(self):
        self.external("live", state="running", exit_code=None, ended_at=None)
        directory = self.artifacts / "live"
        (directory / "events.jsonl").unlink()
        (directory / "final.md").unlink()
        empty = self.data("show", "live")
        self.assertEqual(empty["state"], "running")
        self.assertEqual(empty["steps"], 0)
        for key in ("final_preview", "prompt_preview", "tokens", "resume_cmd", "current", "last_event_at"):
            self.assertIsNone(empty[key])
        command = "echo sample\n" + "例" * 420
        event = dict(type="item.started", item=dict(id="item_0", type="command_execution", command=command))
        (directory / "events.jsonl").write_text(json.dumps(event) + '\n{"type":')
        lines = ["line %d\n" % i for i in range(80)]
        (directory / "stderr.log").write_text("".join(lines))
        for name in ("final.md", "prompt.md"):
            (directory / name).write_text("例" * 50000)
        detail = self.data("show", "live")
        self.assertEqual(detail["stderr_tail"], "".join(lines[-40:]))
        self.assertEqual(detail["final_preview"], "例" * (65536 // 3))
        self.assertEqual(detail["prompt_preview"], detail["final_preview"])
        self.assertEqual(detail["current"]["text"], command.replace("\n", " ")[:160])
        self.assertEqual((detail["timeline"][0]["text"], detail["timeline"][0]["status"]),
                         (command[:300], "running"))
        self.assertEqual(detail["timeline"][0]["at"], None)

    def test_missing_id_and_human_readable_commands(self):
        result = self.cli("show", "missing", "--json")
        self.assertEqual(result.returncode, 3)
        self.assertIn("missing", result.stderr)
        self.assertEqual(result.stdout, "")
        self.external("sample")
        for command in (("ls",), ("show", "sample", "--events", "1")):
            text = self.cli(*command)
            self.assertEqual(text.returncode, 0)
            self.assertIn("Sample run", text.stdout)
            self.assertIn("done", text.stdout)
            self.assertIn("Sample result.", text.stdout)

    def test_large_ls_tail_budget_and_full_show(self):
        self.external("large")
        events = self.artifacts / "large/events.jsonl"
        with events.open("wb") as stream:
            stream.write(b'{"type":"thread.started","thread_id":"early-id"}\n')
            stream.write(b'{"type":"item.completed","item":{"id":"first","type":"agent_message","text":"')
            stream.write(b"x" * 300000 + b'"}}\n')
            stream.write(b'{"type":"item.completed","item":{"id":"last","type":"agent_message","text":"Last."}}\n')
        # Observe the actual read region as well as the externally visible fields.
        parse = runpy.run_path(str(CLI))["parse_log"]
        actual_open = Path.open
        reads = []
        class MeasuredFile:
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.stream.close()
            def __init__(self, path, *args):
                self.stream = actual_open(path, *args)
            def __getattr__(self, name):
                return getattr(self.stream, name)
            def read(self, size=-1):
                start = self.stream.tell()
                chunk = self.stream.read(size)
                reads.append((start, len(chunk)))
                return chunk
        with patch.object(Path, "open", new=lambda path, *args: MeasuredFile(path, *args)):
            parse(events, "codex", False)
        self.assertGreaterEqual(min(pos for pos, _ in reads), events.stat().st_size - 256*1024)
        self.assertLessEqual(sum(size for _, size in reads), 256*1024)
        row, = self.data("ls")["runs"]
        self.assertIsNone(row["steps"])
        self.assertEqual(row["current"]["text"], "Last.")
        detail = self.data("show", "large", "--events", "1")
        self.assertEqual(detail["steps"], 2)
        self.assertEqual(detail["external_session"], "early-id")
        self.assertEqual(detail["timeline"][0]["text"], "Last.")

    def test_large_agy_stream_retains_latest_deltas_and_highest_index(self):
        self.external("agy-large", "agy")
        path = self.artifacts / "agy-large/events.jsonl"
        high = dict(event="step_update", step_update=dict(step_index=20, step_type="tool",
                    tool_name="inspect", state="DONE", tool_info="example"))
        with path.open("wb") as stream:
            stream.write(json.dumps({"padding": "x" * 300000}).encode() + b"\n")
            stream.write(json.dumps(high).encode() + b"\n")
            stream.write((FIXTURES / "agy.jsonl").read_bytes())
        row, = self.data("ls")["runs"]
        detail = self.data("show", "agy-large")
        for data in (row, detail):
            self.assertEqual((data["steps"], data["model"], data["state"]), (21, "gemini-sample", "done"))
            self.assertEqual(data["current"], dict(kind="message", text="Sample result."))
            self.assertIn("conversation-sample", data["resume_cmd"])

    def test_large_claude_transcript_resolves_trailing_tool_result(self):
        self.session("registered")
        path = self.agent("registered", "large", finished=False)
        log = path.read_bytes().splitlines(keepends=True)
        use, result = log[2:4]
        with path.open("wb") as stream:
            stream.write(log[0])
            stream.write(json.dumps({"type": "attachment", "data": "x" * 300000}).encode() + b"\n")
            stream.write(use + log[-1] + result)
        row, = self.data("ls")["runs"]
        detail = self.data("show", "claude-large")
        # The failed call at the start of the tail may continue a streak from before it,
        # so ls reads back further, here to the whole transcript.
        self.assertEqual(row["steps"], 2)
        self.assertEqual(detail["steps"], 2)
        self.assertEqual(row["current"], dict(kind="tool", text="Read sample.txt"))
        self.assertEqual(row["current"], detail["current"])
        self.assertEqual(detail["timeline"][0]["status"], "error")
        self.assertEqual(detail["started_at"], 1767254400123)
        self.assertEqual(row["started_at"], detail["started_at"])

    def test_show_counts_full_log_and_defaults_to_last_200(self):
        self.external("many")
        path = self.artifacts / "many/events.jsonl"
        with path.open("w") as stream:
            for i in range(207):
                item = dict(id=str(i), type="agent_message", text="Message %d" % i)
                print(json.dumps(dict(type="item.completed", item=item)), file=stream)
        detail = self.data("show", "many")
        self.assertEqual(detail["steps"], 207)
        self.assertEqual([s["i"] for s in detail["timeline"]], list(range(7, 207)))

    def timed_large_listing(self, kind):
        # Best of three: one call alone fails now and then on a busy machine (seen at 190-230 ms
        # against a usual 80 ms), which says nothing about the code.
        times = []
        for _ in range(3):
            start = time.perf_counter()
            result = self.invoke([str(CLI), "ls", "--json"])
            times.append(time.perf_counter() - start)
            self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)["runs"]
        self.assertEqual(len(rows), 20)
        print("%s ls --json, 20 × 2 MiB: %s ms" % (kind, " / ".join("%.1f" % (t * 1000) for t in times)),
              file=sys.stderr, end=" ... ")
        self.assertLess(min(times), 0.2)
        return rows

    def test_performance_20_codex_runs_with_2_mib_each(self):
        size = 2 * 1024 * 1024
        data = bytearray()
        index = 0
        while len(data) < size - 512:
            step = dict(id="item_%d" % index, type="command_execution", command="/bin/zsh -lc 'echo sample'",
                        aggregated_output="Sample output.\n", exit_code=0, status="completed")
            data.extend(json.dumps(dict(type="item.completed", item=step)).encode() + b"\n")
            index += 1
        data.extend(b'{"type":"turn.completed"}'.ljust(size-len(data)-1) + b"\n")
        self.assertEqual(len(data), size)
        for n in range(20):
            ident = "perf-%02d" % n
            self.external(ident, state="running", exit_code=None, ended_at=None)
            (self.artifacts / ident / "events.jsonl").write_bytes(data)
        rows = self.timed_large_listing("codex")
        self.assertTrue(all(r["state"] == "running" and r["current"]["text"] == "echo sample" for r in rows))

    def test_performance_20_agy_runs_with_2_mib_of_stream_updates_each(self):
        size = 2 * 1024 * 1024
        updates = [dict(step_type="tool", tool_name="view_file", tool_info={"parameters": {"Path": "sample"}}),
                   dict(step_type="agent_response", text_delta="Example ")]
        for group, update in enumerate(updates):
            step = dict(conversation_id="conversation-sample", step_index=3, state="ACTIVE", **update)
            line = json.dumps(dict(event="step_update", step_update=step)).encode() + b"\n"
            data = (line * (size // len(line)))[:-1].ljust(size - 1) + b"\n"
            for i in range(10):
                ident = "agy-%d-%d" % (group, i)
                self.external(ident, "agy", state="running", exit_code=None, ended_at=None)
                (self.artifacts / ident / "events.jsonl").write_bytes(data)
        for row in self.timed_large_listing("agy"):
            self.assertEqual((row["steps"], row["state"]), (4, "running"))
            expected = "view_file sample" if row["id"].startswith("agy-0-") else ("Example " * 20)
            self.assertEqual(row["current"]["text"], expected)


class HookTests(RunCase):
    def payload(self, source="startup"):
        transcript = self.config / "projects/sample/session-hook.jsonl"
        return dict(session_id="session-hook", transcript_path=str(transcript),
                    cwd=str(self.work), source=source)

    def test_hook_silent_registration_parent_fallback_and_repeat(self):
        data = self.payload()
        path = self.registry / "sessions/session-hook.json"
        for source in ("startup", "resume"):
            data["source"] = source
            env = {} if source == "startup" else dict(CLAUDE_PID=str(os.getpid()), HC_TERMINAL_ID="t2")
            result = self.cli("hook", "session-start", stdin=json.dumps(data), env=env)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
            stored = json.loads(path.read_bytes())
            self.assertEqual(set(stored), set(data) | {"schema", "host", "subagents_dir", "claude_pid", "claude_lstart",
                                                      "hc_terminal", "started_at", "updated_at"})
            self.assertEqual(stored["host"], "claude")
            self.assertEqual({k: stored[k] for k in data}, data)
            self.assertEqual(stored["subagents_dir"], str(Path(data["transcript_path"]).with_suffix("") / "subagents"))
            self.assertEqual((stored["schema"], stored["claude_pid"], stored["claude_lstart"]),
                             (1, os.getpid(), LSTART))
            if source == "startup":
                first = stored["started_at"]
                self.assertEqual(first, stored["updated_at"])
                self.assertIsNone(stored["hc_terminal"])
            else:
                self.assertEqual(stored["started_at"], first)
                self.assertGreater(stored["updated_at"], first)
                self.assertEqual(stored["hc_terminal"], "t2")
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_clear_and_branch_record_the_session_the_process_left(self):
        env = dict(CLAUDE_PID=str(os.getpid()), HC_TERMINAL_ID="t2")
        def start(sid, source, **extra):
            data = dict(self.payload(source), session_id=sid)
            result = self.cli("hook", "session-start", stdin=json.dumps(data), env=dict(env, **extra))
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
            return json.loads((self.registry / "sessions" / (sid + ".json")).read_bytes())
        # Another process's newer session is not this one's past.
        self.put("sessions", "elsewhere", dict(schema=1, host="claude", session_id="elsewhere", claude_pid=1,
                                               claude_lstart=LSTART, started_at=self.now + 10**6,
                                               updated_at=self.now + 10**6, cwd=str(self.work)))
        first = start("first", "startup")
        self.assertNotIn("parent_session", first)
        cleared = start("cleared", "clear")
        self.assertEqual((cleared["parent_session"], cleared["parent_via"]), ("first", "clear"))
        # /resume back to the first session, then /branch: the branch comes from it.
        start("first", "resume")
        branched = start("branched", "fork")
        self.assertEqual((branched["parent_session"], branched["parent_via"]), ("first", "fork"))
        # A compaction (or a resume elsewhere) rewrites the record and keeps the link.
        compacted = start("cleared", "compact")
        self.assertEqual((compacted["source"], compacted["parent_session"], compacted["parent_via"]),
                         ("compact", "first", "clear"))
        self.assertEqual(compacted["started_at"], cleared["started_at"])
        # Startup and resume are no continuation of what the process showed before.
        self.assertNotIn("parent_session", start("fresh", "resume"))
        self.assertEqual(json.loads((self.registry / "processes" / ("%d.json" % os.getpid())).read_bytes()),
                         dict(pid=os.getpid(), lstart=LSTART, session_id="fresh"))
        # The process's own note wins over registry timestamps: another process resuming
        # "fresh" rewrote its record, and a newer record of this process is a stale one.
        self.put("sessions", "fresh", dict(json.loads((self.registry / "sessions/fresh.json").read_bytes()),
                                           claude_pid=1))
        self.put("sessions", "stale", dict(schema=1, host="claude", session_id="stale", claude_pid=os.getpid(),
                                           claude_lstart=LSTART, started_at=self.now + 10**6,
                                           updated_at=self.now + 10**6, cwd=str(self.work)))
        self.assertEqual(start("after-fresh", "clear")["parent_session"], "fresh")
        # A process that started before the hook kept the note: no guess from timestamps
        # (the newest record, "stale", is not where it was).
        note = self.registry / "processes" / ("%d.json" % os.getpid())
        note.unlink()
        self.assertNotIn("parent_session", start("unnoted", "clear"))
        # A listing notes it from Claude Code's own file, so the next /clear knows.
        note.unlink()
        local = time.mktime(time.strptime(LSTART, "%a %b %d %H:%M:%S %Y"))
        (self.config / "sessions").mkdir(parents=True)
        (self.config / "sessions" / ("%d.json" % os.getpid())).write_text(json.dumps(dict(
            pid=os.getpid(), sessionId="unnoted", cwd=str(self.work), startedAt=self.now,
            procStart=time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(local)))))
        self.assertEqual(self.cli("ls", "--json").returncode, 0)
        self.assertEqual(json.loads(note.read_bytes()), dict(pid=os.getpid(), lstart=LSTART, session_id="unnoted"))
        self.assertEqual(start("after-unnoted", "clear")["parent_session"], "unnoted")

    def test_concurrent_hooks_preserve_first_start(self):
        data = self.payload()
        def launch(_):
            return self.cli("hook", "session-start", stdin=json.dumps(data))
        path = self.registry / "sessions/session-hook.json"
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(launch, n) for n in range(5)]
            first = None
            while not all(f.done() for f in futures):
                if path.exists():
                    snapshot = json.loads(path.read_bytes())
                    if first is None:
                        first = snapshot["started_at"]
                    self.assertEqual(snapshot["started_at"], first)
                time.sleep(0.002)
            for f in futures:
                result = f.result()
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(list(path.parent.iterdir()), [path])
        if first is not None:
            self.assertEqual(json.loads(path.read_bytes())["started_at"], first)

    def test_hook_invalid_input_or_registry_failure_still_silent_on_stdout(self):
        bad_id = dict(self.payload(), session_id="../elsewhere")
        for raw in ("{", "{}", json.dumps(bad_id)):
            with self.subTest(raw=raw):
                result = self.cli("hook", "session-start", stdin=raw)
                self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse(self.registry.exists())
        self.registry.touch()
        result = self.cli("hook", "session-start", stdin=json.dumps(self.payload()))
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertTrue(result.stderr.startswith("agent-runs: registry "))

    def test_agy_and_codex_hooks_contracts(self):
        agy_payload = dict(conversationId="agy-sess-1", cwd=str(self.work),
                           workspacePaths=[str(self.work)], transcriptPath="/tmp/t.jsonl")
        for n in range(2):
            res = self.cli("hook", "agy-session-start", stdin=json.dumps(agy_payload),
                           env=dict(HC_TERMINAL_ID="t7"))
            self.assertEqual((res.returncode, res.stderr), (0, ""))
            self.assertEqual(json.loads(res.stdout), {})
            stored = json.loads((self.registry / "sessions/agy-sess-1.json").read_bytes())
            self.assertEqual((stored["host"], stored["session_id"], stored["hc_terminal"],
                              stored["cwd"], stored["lstart"]),
                             ("agy", "agy-sess-1", "t7", str(self.work), LSTART))
            if n == 0:
                first = stored["started_at"]
            else:
                self.assertEqual(stored["started_at"], first)
        ping_res = self.cli("hook", "agy-ping", stdin="{}")
        self.assertEqual((ping_res.returncode, ping_res.stderr), (0, ""))
        self.assertEqual(json.loads(ping_res.stdout), {})
        self.assertTrue((self.registry / "agy.ping").exists())
        bad_agy = self.cli("hook", "agy-session-start", stdin="{")
        self.assertEqual(bad_agy.returncode, 0)
        self.assertEqual(json.loads(bad_agy.stdout), {})

        codex_res = self.cli("hook", "codex-session-start",
                             stdin=json.dumps(dict(cwd=str(self.work), source="startup")),
                             env=dict(CODEX_THREAD_ID="codex-sess-1", HC_TERMINAL_ID="t8"))
        self.assertEqual((codex_res.returncode, codex_res.stdout, codex_res.stderr), (0, "", ""))
        stored_codex = json.loads((self.registry / "sessions/codex-sess-1.json").read_bytes())
        self.assertEqual((stored_codex["host"], stored_codex["session_id"], stored_codex["hc_terminal"],
                          stored_codex["lstart"]), ("codex", "codex-sess-1", "t8", LSTART))


class MultiHostTests(RunCase):
    def make_codex_dbs(self):
        self.codex_home.mkdir(parents=True, exist_ok=True)
        state = sqlite3.connect(str(self.codex_home / "state_5.sqlite"))
        state.executescript("""
            CREATE TABLE threads (
                id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL, created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL, source TEXT NOT NULL, model_provider TEXT NOT NULL,
                cwd TEXT NOT NULL, title TEXT NOT NULL, sandbox_policy TEXT NOT NULL,
                approval_mode TEXT NOT NULL, tokens_used INTEGER NOT NULL DEFAULT 0,
                first_user_message TEXT NOT NULL DEFAULT '', agent_nickname TEXT, agent_role TEXT,
                model TEXT, reasoning_effort TEXT, agent_path TEXT, created_at_ms INTEGER,
                updated_at_ms INTEGER, thread_source TEXT, originator TEXT
            );
            CREATE TABLE thread_spawn_edges (
                parent_thread_id TEXT NOT NULL, child_thread_id TEXT NOT NULL PRIMARY KEY,
                status TEXT NOT NULL
            );
        """)
        history = sqlite3.connect(str(self.codex_home / "thread_history_1.sqlite"))
        history.executescript("""
            CREATE TABLE thread_turns (
                thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, rollout_ordinal INTEGER NOT NULL,
                status TEXT NOT NULL, error_json TEXT, started_at INTEGER, completed_at INTEGER,
                duration_ms INTEGER, first_user_item_id TEXT, final_agent_item_id TEXT,
                PRIMARY KEY (thread_id, turn_id)
            );
            CREATE TABLE thread_items (
                thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL,
                rollout_ordinal INTEGER NOT NULL, created_at_ms INTEGER NOT NULL,
                item_json TEXT NOT NULL, item_type TEXT NOT NULL DEFAULT '',
                started_at_ms INTEGER, completed_at_ms INTEGER,
                PRIMARY KEY (thread_id, turn_id, item_id)
            );
        """)
        return state, history

    def make_agy_db(self):
        self.agy_home.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(self.agy_home / "conversation_summaries.db"))
        con.executescript("""
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                preview TEXT NOT NULL DEFAULT '', step_count INTEGER NOT NULL DEFAULT 0,
                last_modified_time TEXT NOT NULL, workspace_uris TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '',
                project_id TEXT NOT NULL DEFAULT '', agent_name TEXT NOT NULL DEFAULT '',
                parent_conversation_id TEXT NOT NULL DEFAULT '', nesting_depth INTEGER NOT NULL DEFAULT 0,
                not_fully_idle INTEGER NOT NULL DEFAULT 0, killed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE conversation_parents (
                conversation_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL
            );
        """)
        return con

    def test_agy_subagent_conversation_is_not_a_session(self):
        # agy runs SessionStart for a subagent's conversation too, in the same process and
        # terminal and later than its root: it must not displace the root as the session
        # that process is in, nor be listed as a session of its own.
        for sid, at in (("agy-root", self.now - 5000), ("agy-child", self.now - 1000), ("agy-grandchild", self.now - 500)):
            self.put("sessions", sid, dict(schema=1, host="agy", session_id=sid, cwd=str(self.work),
                                           pid=os.getpid(), lstart=LSTART, hc_terminal="t6",
                                           started_at=at, updated_at=at))
        con = self.make_agy_db()
        stamp = "2026-12-02 12:00:00+00:00"
        con.executemany("INSERT INTO conversation_summaries (conversation_id, last_modified_time, "
                        "parent_conversation_id, status) VALUES (?, ?, ?, ?)",
                        [("agy-root", stamp, "", "CASCADE_RUN_STATUS_IDLE"),
                         ("agy-child", stamp, "agy-root", "CASCADE_RUN_STATUS_IDLE")])
        con.execute("INSERT INTO conversation_parents VALUES ('agy-grandchild', 'agy-child')")
        con.commit()
        con.close()
        # A wrapper run started inside the subagent names the subagent's conversation.
        self.external("codex-20261202-180000-321", parent_host="agy", parent_session="agy-child", hc_terminal="t6")
        listing = self.data("ls", "--terminal", "t6")
        self.assertEqual([(s["session_id"], s["alive"], s["active"]) for s in listing["sessions"]],
                         [("agy-root", True, True)])
        self.assertEqual([(r["id"], r["session"]) for r in listing["runs"]],
                         [("codex-20261202-180000-321", "agy-root")])
        self.assertEqual([r["id"] for r in self.data("ls", "--session", "agy-root")["runs"]],
                         ["codex-20261202-180000-321"])

        # A middle conversation known only from conversation_parents still links its subagent
        # to the root, once its own registration is dropped.
        self.put("sessions", "agy-middle", dict(schema=1, host="agy", session_id="agy-middle", cwd=str(self.work),
                                                pid=os.getpid(), lstart=LSTART, hc_terminal="t6",
                                                started_at=self.now - 800, updated_at=self.now - 800))
        con = sqlite3.connect(str(self.agy_home / "conversation_summaries.db"))
        recent = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime(self.now / 1000))
        con.execute("INSERT INTO conversation_parents VALUES ('agy-middle', 'agy-root')")
        con.execute("INSERT INTO conversation_summaries (conversation_id, last_modified_time, "
                    "parent_conversation_id, status) VALUES ('agy-leaf', ?, 'agy-middle', 'CASCADE_RUN_STATUS_IDLE')",
                    (recent,))
        con.commit()
        con.close()
        listing = self.data("ls", "--terminal", "t6")
        self.assertEqual([s["session_id"] for s in listing["sessions"]], ["agy-root"])
        self.assertIn(("agy-sub-agy-leaf", "agy-root"), [(r["id"], r["session"]) for r in listing["runs"]])

        # An agy folder we may not enter: the listing goes on and says why Gemini is missing;
        # with no parents to go by, the registrations stay as they are.
        self.agy_home.chmod(0)
        self.addCleanup(self.agy_home.chmod, 0o755)
        result = self.cli("ls", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        listing = json.loads(result.stdout)
        # (agy-grandchild is the process's newest; the wrapper run keeps the session it recorded)
        self.assertEqual(sorted((s["session_id"], s["active"]) for s in listing["sessions"]),
                         [("agy-child", False), ("agy-grandchild", True)])
        self.assertTrue(any("Gemini" in w for w in listing["warnings"]), listing["warnings"])

    def test_external_claude_run_and_multi_host_session_following(self):
        self.put("sessions", "agy-host", dict(
            schema=1, host="agy", session_id="agy-host", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t6",
            started_at=self.now - 5000, updated_at=self.now))
        self.external("claude-20261202-180000-123", kind="claude", mode="auto", sandbox=None,
                      model=None, effort="high", result_status="success",
                      parent_host="agy", parent_session="agy-host", hc_terminal="t1")
        events = self.artifacts / "claude-20261202-180000-123/events.jsonl"
        lines = events.read_bytes().splitlines(keepends=True)
        filler = json.dumps({"type": "progress", "pad": "x" * 1000}).encode() + b"\n"
        events.write_bytes(lines[0] + filler * 300 + b"".join(lines[1:]))

        listing = self.data("ls", "--terminal", "t6")
        self.assertEqual(listing["sessions"][0]["host"], "agy")
        row, = listing["runs"]
        self.assertEqual((row["kind"], row["source"], row["state"], row["terminal"], row["session"]),
                         ("claude", "external", "done", "t6", "agy-host"))
        self.assertEqual(row["model"], "claude-sample")
        self.assertIn("claude-session-sample", row["resume_cmd"])

        detail = self.data("show", "claude-20261202-180000-123")
        self.assertEqual((detail["source"], detail["external_session"], detail["steps"]),
                         ("external", "claude-session-sample", 2))
        self.assertEqual(detail["tokens"], dict(input=23, output=7, cached=11, reasoning=0))
        self.assertEqual([(s["kind"], s["text"], s["status"]) for s in detail["timeline"]],
                         [("tool", "Read sample.txt", "ok"), ("message", "Sample result.", "ok")])

        # Error result marks external claude run failed (both from log and recorded fallback).
        err_rec = self.external("claude-20261202-180001-124", kind="claude", mode="auto", sandbox=None,
                                result_status="error_max_turns")
        err_events = Path(err_rec["run_dir"]) / "events.jsonl"
        err_events.write_text(json.dumps(dict(type="result", subtype="error_max_turns",
                                              is_error=True, session_id="claude-err",
                                              result="Max turns reached.")) + "\n")
        err_run = next(r for r in self.data("ls")["runs"] if r["id"] == "claude-20261202-180001-124")
        self.assertEqual((err_run["state"], err_run["state_reason"]), ("failed", "结果状态 error_max_turns"))
        err_detail = self.data("show", "claude-20261202-180001-124")
        self.assertEqual(err_detail["timeline"][-1]["kind"], "error")

    def test_codex_subagents_interactive_nested_and_desktop_filtering(self):
        # Registered interactive Codex session (t3) and Claude session (t4) with codex-run.
        self.put("sessions", "codex-cli-parent", dict(
            schema=1, host="codex", session_id="codex-cli-parent", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t3",
            started_at=self.now - 10000, updated_at=self.now))
        self.put("sessions", "codex-dead-parent", dict(
            schema=1, host="codex", session_id="codex-dead-parent", cwd=str(self.work),
            pid=DEAD_PID, lstart=LSTART, hc_terminal="t9",
            started_at=self.now - 10000, updated_at=self.now))
        self.session("claude-host", terminal="t4")
        self.external("codex-20261202-152100-100", kind="codex", state="running", exit_code=None,
                      ended_at=None, external_session="codex-exec-parent",
                      parent_host="claude", parent_session="claude-host", hc_terminal="t1")

        state, history = self.make_codex_dbs()
        rollout = self.codex_home / "rollout-pitch.jsonl"
        rollout.write_text(
            json.dumps({"type": "response_item", "payload": {
                "type": "agent_message", "content": [{"type": "input_text", "text": "Inspect pitch data."}]}}) + "\n"
            + json.dumps({"type": "event_msg", "payload": {
                "type": "token_count", "info": {"total_token_usage": {
                    "input_tokens": 500, "output_tokens": 80,
                    "cached_input_tokens": 200, "reasoning_output_tokens": 20}}}}) + "\n")
        now_s = self.now // 1000
        thread_rows = [
            ("codex-cli-parent", "", now_s - 60, now_s, "cli", "openai", str(self.work), "Main CLI", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "max", None, self.now - 60000, self.now, "user", "codex_cli_rs"),
            ("codex-dead-parent", "", now_s - 60, now_s, "cli", "openai", str(self.work), "Dead CLI", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "max", None, self.now - 60000, self.now, "user", "codex_cli_rs"),
            ("codex-exec-parent", "", now_s - 60, now_s, "exec", "openai", str(self.work), "Exec", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "ultra", None, self.now - 60000, self.now, "user", "codex_exec"),
            ("desktop-parent", "", now_s - 60, now_s, "desktop", "openai", str(self.work), "Desktop", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "max", None, self.now - 60000, self.now, "user", "Codex Desktop"),
            ("sub-nested", str(rollout), now_s - 30, now_s - 5, "subagent", "openai", str(self.work), "", "{}", "never",
             580, "", "Rawls", None, "gpt-6.2-astra", "max", "/root/pitch", self.now - 30000, self.now - 5000, "subagent", "codex_exec"),
            ("sub-live", "", now_s - 20, now_s, "subagent", "openai", str(self.work), "", "{}", "never",
             120, "Check build", "Maxwell", "explorer", "gpt-6.2-sol", "high", "/root/check", self.now - 20000, self.now, "subagent", "codex_cli_rs"),
            ("sub-failed", "", now_s - 20, now_s - 2, "subagent", "openai", str(self.work), "Broken job", "{}", "never",
             0, "", "Bohr", None, "gpt-6.2-sol", "high", None, self.now - 20000, self.now - 2000, "subagent", "codex_cli_rs"),
            ("sub-killed", "", now_s - 20, now_s - 3, "subagent", "openai", str(self.work), "Stopped job", "{}", "never",
             0, "", "Mill", None, "gpt-6.2-sol", "high", None, self.now - 20000, self.now - 3000, "subagent", "codex_cli_rs"),
            ("sub-orphan", "", now_s - 20, now_s - 1, "subagent", "openai", str(self.work), "Orphan job", "{}", "never",
             0, "", "Locke", None, "gpt-6.2-sol", "high", None, self.now - 20000, self.now - 1000, "subagent", "codex_cli_rs"),
            ("sub-desktop", "", now_s - 20, now_s, "subagent", "openai", str(self.work), "Desktop child", "{}", "never",
             0, "", "Kant", None, "gpt-6.2-astra", "max", "/root/ui", self.now - 20000, self.now, "subagent", "Codex Desktop"),
        ]
        state.executemany("INSERT INTO threads VALUES (" + ",".join("?" * 21) + ")", thread_rows)
        state.executemany("INSERT INTO thread_spawn_edges VALUES (?, ?, ?)", [
            ("codex-exec-parent", "sub-nested", "open"),
            ("codex-cli-parent", "sub-live", "open"),
            ("codex-cli-parent", "sub-failed", "open"),
            ("codex-cli-parent", "sub-killed", "closed"),
            ("codex-dead-parent", "sub-orphan", "open"),
            ("desktop-parent", "sub-desktop", "open"),
        ])
        state.commit()
        state.close()

        history.executemany("INSERT INTO thread_turns VALUES (" + ",".join("?" * 10) + ")", [
            ("sub-nested", "turn-1", 1, "completed", None, now_s - 30, now_s - 5, 25000, None, "msg-final"),
            ("sub-live", "turn-2", 1, "inProgress", None, now_s - 20, None, None, None, None),
            ("sub-failed", "turn-3", 1, "failed", json.dumps({"message": "Rate limit"}), now_s - 20, now_s - 2, 18000, None, None),
            ("sub-killed", "turn-4", 1, "interrupted", None, now_s - 20, now_s - 3, 17000, None, None),
            ("sub-orphan", "turn-5", 1, "inProgress", None, now_s - 20, None, None, None, None),
        ])
        history.executemany("INSERT INTO thread_items VALUES (" + ",".join("?" * 9) + ")", [
            ("sub-nested", "turn-1", "cmd-1", 1, self.now - 25000,
             json.dumps({"command": "/bin/zsh -lc 'pytest -q'", "status": "completed", "exitCode": 0, "durationMs": 400}),
             "commandExecution", self.now - 25000, self.now - 24600),
            ("sub-nested", "turn-1", "msg-final", 2, self.now - 6000,
             json.dumps({"text": "Pitch report ready."}), "agentMessage", self.now - 6000, self.now - 5000),
            ("sub-live", "turn-2", "ws-1", 1, self.now - 1000,
             json.dumps({"query": "codex hooks"}), "webSearch", self.now - 1000, self.now - 500),
        ])
        history.commit()
        history.close()

        listing = self.data("ls")
        by_id = {r["id"]: r for r in listing["runs"]}
        # Codex Desktop subagent must be excluded.
        self.assertNotIn("codex-sub-sub-desktop", by_id)
        # Nested subagent under codex-run inherits Claude session + terminal t4.
        nested = by_id["codex-sub-sub-nested"]
        self.assertEqual((nested["kind"], nested["source"], nested["title"], nested["subtype"],
                          nested["session"], nested["terminal"], nested["state"], nested["steps"]),
                         ("codex", "subagent", "pitch", "Rawls", "claude-host", "t4", "done", 2))
        self.assertEqual(nested["current"], dict(kind="message", text="Pitch report ready."))
        self.assertIsNone(nested["resume_cmd"])
        # Terminal filter finds both codex-run and its nested subagent on t4.
        t4_ids = {r["id"] for r in self.data("ls", "--terminal", "t4")["runs"]}
        self.assertEqual(t4_ids, {"codex-20261202-152100-100", "codex-sub-sub-nested"})
        # show keeps the same session/terminal + rollout tokens/prompt + --events 0 keeps current.
        detail = self.data("show", "codex-sub-sub-nested")
        self.assertEqual((detail["session"], detail["terminal"], detail["final_preview"], detail["prompt_preview"]),
                         ("claude-host", "t4", "Pitch report ready.", "Inspect pitch data."))
        self.assertEqual(detail["tokens"], dict(input=500, output=80, cached=200, reasoning=20))
        self.assertEqual([(s["kind"], s["text"], s["detail"]) for s in detail["timeline"]],
                         [("command", "pytest -q", "退出码 0"), ("message", "Pitch report ready.", None)])
        zero_events = self.data("show", "codex-sub-sub-nested", "--events", "0")
        self.assertEqual((zero_events["timeline"], zero_events["current"]),
                         ([], dict(kind="message", text="Pitch report ready.")))
        # Interactive CLI subagents states & host session metadata.
        self.assertEqual((by_id["codex-sub-sub-live"]["state"], by_id["codex-sub-sub-live"]["terminal"],
                          by_id["codex-sub-sub-live"]["subtype"]), ("running", "t3", "explorer"))
        self.assertEqual((by_id["codex-sub-sub-failed"]["state"], by_id["codex-sub-sub-failed"]["state_reason"]),
                         ("failed", "Rate limit"))
        self.assertEqual((by_id["codex-sub-sub-killed"]["state"], by_id["codex-sub-sub-killed"]["state_reason"]),
                         ("killed", "已中断"))
        self.assertEqual((by_id["codex-sub-sub-orphan"]["state"], by_id["codex-sub-sub-orphan"]["state_reason"]),
                         ("orphaned", "所属会话已结束，子代理未完成"))
        sess_hosts = {s["session_id"]: s["host"] for s in listing["sessions"]}
        self.assertEqual(sess_hosts["codex-cli-parent"], "codex")

    def test_subagents_belong_to_the_run_that_spawned_them(self):
        # Every run that resumes one Codex or agy session records the same session id.
        # A subagent belongs to the run it was spawned in: while a resume runs, its
        # subagents are live, though the earlier runs of the session have ended.
        self.session("claude-first", terminal="t4")
        self.session("claude-second", terminal="t5")
        for kind, ext in (("codex", "thread-sample"), ("agy", "conversation-sample")):
            self.external(kind + "-first", kind, external_session=ext, started_at=self.now - 60000,
                          ended_at=self.now - 50000, parent_host="claude", parent_session="claude-first")
            self.external(kind + "-second", kind, mode="resume", resume_of=ext, external_session=ext,
                          started_at=self.now - 40000, ended_at=self.now - 30000,
                          parent_host="claude", parent_session="claude-second")
            # A running wrapper has not recorded the session id yet: its events name it.
            self.external(kind + "-third", kind, mode="resume", resume_of=ext, state="running",
                          exit_code=None, started_at=self.now - 20000, ended_at=None,
                          parent_host="claude", parent_session="claude-second")

        state, history = self.make_codex_dbs()
        now_s = self.now // 1000
        thread = lambda tid, created, updated, nick: (
            tid, "", created // 1000, updated // 1000, "subagent", "openai", str(self.work), "", "{}", "never",
            0, "", nick, None, "gpt-6.2-astra", "max", "/root/" + nick.lower(), created, updated,
            "subagent", "codex_exec")
        state.executemany("INSERT INTO threads VALUES (" + ",".join("?" * 21) + ")", [
            ("thread-sample", "", now_s - 60, now_s, "exec", "openai", str(self.work), "Exec", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "max", None, self.now - 60000, self.now, "user", "codex_exec"),
            # Left unfinished when the first run ended.
            thread("sub-early", self.now - 55000, self.now - 51000, "Hume"),
            thread("sub-now", self.now - 15000, self.now - 500, "Plato"),
        ])
        state.executemany("INSERT INTO thread_spawn_edges VALUES (?, ?, ?)",
                          [("thread-sample", "sub-early", "open"), ("thread-sample", "sub-now", "open")])
        state.commit()
        state.close()
        history.executemany("INSERT INTO thread_turns VALUES (" + ",".join("?" * 10) + ")", [
            ("sub-early", "turn-1", 1, "inProgress", None, now_s - 55, None, None, None, None),
            ("sub-now", "turn-2", 1, "inProgress", None, now_s - 15, None, None, None, None),
        ])
        history.commit()
        history.close()

        con = self.make_agy_db()
        recent = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime(self.now / 1000))
        con.execute("INSERT INTO conversation_summaries (conversation_id, title, last_modified_time, "
                    "parent_conversation_id, status, not_fully_idle) VALUES "
                    "('agy-kid', 'Gemini kid', ?, 'conversation-sample', 'CASCADE_RUN_STATUS_RUNNING', 1)",
                    (recent,))
        con.commit()
        con.close()
        (self.agy_home / "brain/agy-kid").mkdir(parents=True)

        by_id = {r["id"]: r for r in self.data("ls")["runs"]}
        self.assertEqual([(by_id[i]["state"], by_id[i]["session"], by_id[i]["terminal"])
                          for i in ("codex-sub-sub-now", "agy-sub-agy-kid", "codex-sub-sub-early")],
                         [("running", "claude-second", "t5"), ("running", "claude-second", "t5"),
                          ("orphaned", "claude-first", "t4")])
        self.assertEqual({r["id"] for r in self.data("ls", "--session", "claude-first")["runs"]},
                         {"codex-first", "agy-first", "codex-sub-sub-early"})
        self.assertEqual({r["id"] for r in self.data("ls", "--terminal", "t5")["runs"]},
                         {"codex-second", "codex-third", "agy-second", "agy-third",
                          "codex-sub-sub-now", "agy-sub-agy-kid"})
        for ident in ("codex-sub-sub-now", "agy-sub-agy-kid"):
            detail = self.data("show", ident)
            self.assertEqual((detail["state"], detail["session"]), ("running", "claude-second"))

    def test_agy_subagents_transcript_presence_and_truncation(self):
        self.put("sessions", "agy-reg-parent", dict(
            schema=1, host="agy", session_id="agy-reg-parent", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t5",
            started_at=self.now - 10000, updated_at=self.now))
        self.session("claude-host", terminal="t7")
        self.external("agy-20261202-153000-200", kind="agy", state="running", exit_code=None,
                      ended_at=None, external_session="agy-exec-parent",
                      parent_host="claude", parent_session="claude-host", hc_terminal="t1")

        con = self.make_agy_db()
        # Use a 5-digit fractional second timestamp to verify Python 3.9 compatibility.
        recent_iso = time.strftime("%Y-%m-%d %H:%M:%S.30561+00:00", time.gmtime(self.now / 1000))
        ws_json = json.dumps(["file://" + str(self.work)])
        con.executemany("INSERT INTO conversation_summaries VALUES (" + ",".join("?" * 14) + ")", [
            ("agy-done", "", "", 6, recent_iso, ws_json, "CASCADE_RUN_STATUS_IDLE", "", "p", "research",
             "agy-reg-parent", 1, 0, 0),
            ("agy-live", "Live task", "", 2, recent_iso, ws_json, "CASCADE_RUN_STATUS_RUNNING", "", "p", "self",
             "agy-exec-parent", 1, 1, 0),
            ("agy-killed", "Killed task", "", 1, recent_iso, ws_json, "CASCADE_RUN_STATUS_IDLE", "", "p", "research",
             "agy-reg-parent", 1, 0, 1),
            ("agy-orphan", "Orphan task", "", 1, recent_iso, ws_json, "CASCADE_RUN_STATUS_RUNNING", "", "p", "research",
             "agy-unreg-dead", 1, 1, 0),
        ])
        con.commit()
        con.close()

        # Unlocked presence file for agy-unreg-dead indicates closed agy process -> orphaned.
        presence = self.agy_home / "presence"
        presence.mkdir(parents=True)
        (presence / "agy-unreg-dead.lock").touch()

        # Full transcript for agy-done (plus a large padded line to verify line-0 prompt/title recovery).
        tdir = self.agy_home / "brain/agy-done/.system_generated/logs"
        tdir.mkdir(parents=True)
        t_lines = [
            {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "status": "DONE",
             "created_at": "2026-12-02T09:56:52Z",
             "content": "<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-02T09:56:52Z sender=agy-reg-parent content=# Check fixtures\nInspect files.\n</SYSTEM_MESSAGE>"},
            {"step_index": 1, "source": "MODEL", "type": "GENERIC", "status": "DONE",
             "created_at": "2026-12-02T09:56:52Z", "content": "x" * 300000},
            {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
             "created_at": "2026-12-02T09:56:53Z", "model": "gemini-3.5-flash-lite",
             "input_tokens": 100, "cache_read_tokens": 40, "output_tokens": 20,
             "tool_calls": [{"name": "read_file", "args": {"Path": '"/tmp/sample.txt"'}}]},
            {"step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "DONE",
             "created_at": "2026-12-02T09:56:56Z", "content": "ok"},
            {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
             "created_at": "2026-12-02T09:56:56Z", "model": "gemini-3.5-flash-lite",
             "input_tokens": 50, "cache_read_tokens": 30, "output_tokens": 10,
             "tool_calls": [{"name": "send_message", "args": {"Message": '"Report from Gemini."', "Recipient": '"agy-reg-parent"'}}]},
        ]
        (tdir / "transcript.jsonl").write_text("\n".join(json.dumps(x) for x in t_lines) + "\n")

        listing = self.data("ls")
        by_id = {r["id"]: r for r in listing["runs"]}
        done = by_id["agy-sub-agy-done"]
        self.assertEqual((done["kind"], done["source"], done["title"], done["subtype"],
                          done["session"], done["terminal"], done["state"], done["model"]),
                         ("agy", "subagent", "Check fixtures", "research",
                          "agy-reg-parent", "t5", "done", "gemini-3.5-flash-lite"))
        self.assertEqual(by_id["agy-sub-agy-live"]["session"], "claude-host")
        self.assertEqual(by_id["agy-sub-agy-live"]["terminal"], "t7")
        self.assertEqual(by_id["agy-sub-agy-live"]["state"], "running")
        self.assertEqual((by_id["agy-sub-agy-killed"]["state"], by_id["agy-sub-agy-killed"]["state_reason"]),
                         ("killed", "已停止"))
        self.assertEqual((by_id["agy-sub-agy-orphan"]["state"], by_id["agy-sub-agy-orphan"]["state_reason"]),
                         ("orphaned", "所属会话已结束，子代理未完成"))

        detail = self.data("show", "agy-sub-agy-done")
        self.assertEqual((detail["prompt_preview"], detail["final_preview"]),
                         ("# Check fixtures\nInspect files.", "Report from Gemini."))
        self.assertEqual(detail["tokens"], dict(input=150, output=30, cached=70, reasoning=0))
        self.assertEqual([(s["kind"], s["text"], s["status"], s["duration_s"]) for s in detail["timeline"]],
                         [("tool", "read_file /tmp/sample.txt", "ok", 3.0),
                          ("message", "Report from Gemini.", "ok", 0)])

    def test_runs_of_other_clis_read_with_their_parser(self):
        events = (FIXTURES / "opencode.jsonl").read_text()
        cases = {
            # A clean finish ends on reason "stop"; any other reason did not finish.
            "oc-stop": (events, {}, ("done", None)),
            "oc-length": (events.replace('"reason": "stop"', '"reason": "length"'), {}, ("failed", "结果状态 length")),
            # An error event fails the run even when the CLI exits 0.
            "oc-error": ((FIXTURES / "opencode-error.jsonl").read_text(), {}, ("failed", "Model unavailable: sample/none")),
            "oc-running": (events, dict(state="running", exit_code=None, ended_at=None), ("running", None)),
        }
        for ident, (text, changes, outcome) in cases.items():
            self.external(ident, "opencode", fixture="opencode.jsonl", parser="opencode", resumable=True,
                          mode="default", sandbox=None, **changes)
            (self.artifacts / ident / "events.jsonl").write_text(text)
        # A failure the wrapper recorded counts though the events no longer show it
        # (the output directory was reused, or the tail read misses it).
        self.external("oc-recorded", "opencode", fixture="opencode.jsonl", parser="opencode", resumable=True,
                      failure="Model unavailable: sample/none")
        # Text before a tool call is not the reply: a run that stops after the call has none.
        cut = events.splitlines(keepends=True)
        before = json.loads(cut[6])
        before["part"]["messageID"] = "msg_1"
        self.external("oc-cut", "opencode", fixture="opencode.jsonl", parser="opencode", resumable=True)
        (self.artifacts / "oc-cut/events.jsonl").write_text(json.dumps(before) + "\n" + "".join(cut[2:4])
                                                            + (FIXTURES / "opencode-error.jsonl").read_text())
        # One declared "text": every line is model output, JSON or not.
        self.external("plain", "toolx", fixture="opencode.jsonl", parser="text", resumable=False)
        (self.artifacts / "plain/events.jsonl").write_text('Working...\n\n{"type": "step", "kind": "command"}\nAll done.\n')
        # Runs of another kind without a parser, from custom runners of an earlier version (one
        # could be called opencode): step lines as before, and three identical failing commands are a loop.
        step = dict(type="step", kind="command", text="make test", status="error", detail="exit 2")
        for ident, kind in (("legacy", "toolx"), ("legacy-oc", "opencode")):
            self.external(ident, kind, fixture="opencode.jsonl", state="running", exit_code=None, ended_at=None)
            (self.artifacts / ident / "events.jsonl").write_text(
                "Working...\n" + "".join(json.dumps(step) + "\n" for _ in range(3)))
        # A provider that numbers calls per message reuses the call id: each part is its own step.
        failing = json.loads(cut[3])
        loop = []
        for n in range(3):
            failing["part"].update(id="functions.bash:0", partID="prt_loop%d" % n, messageID="msg_loop%d" % n)
            loop.append(json.dumps(failing) + "\n")
        self.external("oc-loop", "opencode", fixture="opencode.jsonl", parser="opencode", resumable=True,
                      state="running", exit_code=None, ended_at=None)
        (self.artifacts / "oc-loop/events.jsonl").write_text(cut[0] + "".join(loop))
        listed = {r["id"]: r for r in self.data("ls")["runs"]}
        for ident, (_, _, outcome) in cases.items():
            with self.subTest(run=ident):
                self.assertEqual((listed[ident]["state"], listed[ident]["state_reason"]), outcome)
                self.assertEqual(listed[ident]["resume_cmd"],
                                 'agent-run opencode -C %s -r ses_sample "..."' % shlex.quote(str(self.work)))
        self.assertEqual(listed["oc-running"]["current"], dict(kind="message", text="Sample result."))
        self.assertEqual((listed["oc-recorded"]["state"], listed["oc-recorded"]["state_reason"]),
                         ("failed", "Model unavailable: sample/none"))
        shown = self.data("show", "plain")
        self.assertEqual([(s["kind"], s["text"]) for s in shown["timeline"]],
                         [("message", "Working..."), ("message", '{"type": "step", "kind": "command"}'),
                          ("message", "All done.")])
        self.assertIsNone(shown["resume_cmd"])
        for ident in ("legacy", "legacy-oc"):
            shown = self.data("show", ident)
            self.assertEqual([(s["kind"], s["text"], s["status"]) for s in shown["timeline"]],
                             [("message", "Working...", "ok")] + [("command", "make test", "error")] * 3)
            self.assertEqual((shown["state"], shown["state_reason"]), ("stalled", "连续 3 次重复失败：make test"))
            self.assertIsNone(shown["resume_cmd"])
        shown = self.data("show", "oc-loop")
        self.assertEqual([(s["kind"], s["text"], s["status"]) for s in shown["timeline"]],
                         [("command", "make test", "error")] * 3)
        self.assertEqual((shown["state"], shown["state_reason"]), ("stalled", "连续 3 次重复失败：make test"))
        # Steps first seen finished begin at their own start, not a duration earlier.
        shown = self.data("show", "oc-stop")
        self.assertEqual([s["at"] for s in shown["timeline"]],
                         [1767254400100, 1767254400500, 1767254401000, 1767254402200])
        digest = self.cli("digest", "opencode", str(self.artifacts / "oc-stop/events.jsonl"))
        self.assertEqual(json.loads(digest.stdout), dict(session="ses_sample", final="Sample result.", status="stop",
                                                         error=None, model=None, effort=None))
        digest = self.cli("digest", "opencode", str(self.artifacts / "oc-error/events.jsonl"))
        self.assertEqual(json.loads(digest.stdout), dict(session="ses_sample", final=None, status=None,
                                                         error="Model unavailable: sample/none", model=None,
                                                         effort=None))
        digest = self.cli("digest", "opencode", str(self.artifacts / "oc-cut/events.jsonl"))
        self.assertEqual(json.loads(digest.stdout), dict(session="ses_sample", final=None, status=None,
                                                         error="Model unavailable: sample/none", model=None,
                                                         effort=None))
        digest = self.cli("digest", "text", str(self.artifacts / "plain/events.jsonl"))
        self.assertEqual(json.loads(digest.stdout)["final"],
                         'Working...\n\n{"type": "step", "kind": "command"}\nAll done.\n')
        self.assertEqual(self.cli("digest", "codex", "x").returncode, 2)

    def opencode_record(self, ident, session="ses_sample", **changes):
        """An agent-run opencode record of the given session (from now - 2 s, see external)."""
        self.external(ident, "opencode", fixture="opencode.jsonl", parser="opencode", resumable=True,
                      mode="default", sandbox=None, **changes)
        events = (FIXTURES / "opencode.jsonl").read_text().replace('"ses_sample"', '"%s"' % session)
        (self.artifacts / ident / "events.jsonl").write_text(events)

    def test_opencode_model_and_effort_come_from_its_database(self):
        now = self.now
        running = dict(state="running", exit_code=None, ended_at=None)
        # As the wrapper records them: -m split into model and effort, or nothing.
        self.opencode_record("oc-running", **running, model=None, effort=None)
        self.opencode_record("oc-stopped", "ses_s", state="killed", exit_code=143, signal="TERM",
                             model="given/model", effort="max")
        self.opencode_record("oc-default", "ses_d", **running, model=None, effort=None)
        self.opencode_record("oc-unknown", "ses_u", **running, model="given/model", effort=None)
        # One session resumed with another model: each run shows its own replies, and a resume
        # that ended before replying has none.
        self.opencode_record("oc-earlier", "ses_r", started_at=now - 60000, ended_at=now - 50000,
                             model=None, effort=None)
        self.opencode_record("oc-later", "ses_r", **running, model=None, effort=None)
        self.opencode_record("oc-noreply", "ses_n", **running, model=None, effort=None)
        # What the wrapper read back when the run finished is kept: no second look.
        self.opencode_record("oc-actual", model="kept/model", effort=None, model_actual=True)
        # The database the run used, as opencode told the wrapper (a runner's env can move it).
        elsewhere = self.base / "elsewhere/opencode.db"
        self.opencode_record("oc-elsewhere", "ses_e", **running, model=None, effort=None, session_db=str(elsewhere))
        self.opencode_record("oc-memory", **running, model=None, effort=None, session_db=":memory:")
        # Stopped right after an event too big for the tail: the listing finds the same.
        self.opencode_record("oc-huge", "ses_h", state="killed", exit_code=137, signal="KILL", model=None, effort=None)
        huge = dict(type="tool_use", timestamp=now - 500, sessionID="ses_h",
                    part=dict(id="call_9", partID="prt_9", messageID="msg_9", type="tool", tool="read",
                              state=dict(status="completed", input=dict(path="/tmp/big"), output="x" * 300000)))
        with (self.artifacts / "oc-huge/events.jsonl").open("a") as events:
            events.write(json.dumps(huge) + "\n")

        def shown():
            listed = self.data("ls")
            self.assertEqual(listed["warnings"], [])
            return {r["id"]: (r["model"], r["effort"]) for r in listed["runs"]}

        recorded = {"oc-running": (None, None), "oc-stopped": ("given/model", "max"), "oc-default": (None, None),
                    "oc-unknown": ("given/model", None), "oc-earlier": (None, None), "oc-later": (None, None),
                    "oc-noreply": (None, None), "oc-actual": ("kept/model", None), "oc-elsewhere": (None, None),
                    "oc-memory": (None, None), "oc-huge": (None, None)}
        # No database yet (opencode never ran here): what the wrapper recorded.
        self.assertEqual(shown(), recorded)
        # A model without variant runs at its default effort.
        sample = dict(id="sample-model", providerID="sample", variant="high")
        self.opencode_replies(("ses_r", now - 55000, dict(id="first-model", providerID="sample")),
                              ("ses_n", now - 55000, dict(id="old-model", providerID="sample")),
                              ("ses_sample", now - 1800, sample), ("ses_s", now - 1500, sample),
                              ("ses_d", now - 1500, dict(id="bare-model")), ("ses_h", now - 1500, sample),
                              ("ses_r", now - 1000, dict(id="other-model", providerID="sample", variant="low")))
        self.opencode_replies(("ses_e", now - 1000, dict(id="isolated-model", providerID="sample")), path=elsewhere)
        expected = dict(recorded)
        expected.update({"oc-running": ("sample/sample-model", "high"), "oc-stopped": ("sample/sample-model", "high"),
                         "oc-default": ("bare-model", "default"), "oc-earlier": ("sample/first-model", "default"),
                         "oc-later": ("sample/other-model", "low"), "oc-elsewhere": ("sample/isolated-model", "default"),
                         "oc-huge": ("sample/sample-model", "high")})
        self.assertEqual(shown(), expected)
        for ident in ("oc-running", "oc-huge"):
            shown_one = self.data("show", ident)
            self.assertEqual((shown_one["model"], shown_one["effort"]), ("sample/sample-model", "high"))
        events = str(self.artifacts / "oc-running/events.jsonl")
        for args, used in (([], ["sample/sample-model", "high"]),
                           (["--since", str(now - 2000)], ["sample/sample-model", "high"]),
                           (["--since", str(now)], [None, None]),
                           (["--session-db", str(elsewhere)], [None, None])):
            with self.subTest(digest=args):
                digest = json.loads(self.cli("digest", "opencode", events, *args).stdout)
                self.assertEqual([digest["model"], digest["effort"]], used)
        # Another layout, or not a database: as if unknown, without a warning.
        path = self.base / "home/.local/share/opencode/opencode.db"
        path.unlink()
        path.write_text("not a database")
        self.assertEqual(shown()["oc-running"], (None, None))
        path.unlink()
        con = sqlite3.connect(str(path))
        con.execute("CREATE TABLE session_message (session_id text, seq integer, data text)")
        con.commit()
        con.close()
        self.assertEqual(shown()["oc-stopped"], ("given/model", "max"))
        # Found from this environment as opencode finds it: XDG_DATA_HOME, then OPENCODE_DB in it.
        moved = self.base / "xdg/opencode/other.db"
        self.opencode_replies(("ses_sample", now - 1000, dict(id="moved-model", providerID="sample")), path=moved)
        self.env.update(XDG_DATA_HOME=str(self.base / "xdg"), OPENCODE_DB="other.db")
        self.assertEqual(shown()["oc-running"], ("sample/moved-model", "default"))

    def test_a_locked_opencode_database_is_waited_on_once_per_listing(self):
        path = self.opencode_replies(("ses_sample", self.now - 1000, dict(id="sample-model", providerID="sample")))
        for n in range(12):
            self.opencode_record("oc-%02d" % n, state="running", exit_code=None, ended_at=None,
                                 model="given/model", effort=None)
        lock = sqlite3.connect(str(path), isolation_level=None)
        self.addCleanup(lock.close)
        lock.execute("BEGIN EXCLUSIVE")
        start = time.monotonic()
        listed = self.data("ls")
        elapsed = time.monotonic() - start
        self.assertEqual({r["model"] for r in listed["runs"]}, {"given/model"})
        self.assertLess(elapsed, 1.5)  # one wait of 0.2 s, not one per run
        lock.execute("ROLLBACK")
        self.assertEqual({r["model"] for r in self.data("ls")["runs"]}, {"sample/sample-model"})

    def test_one_opencode_connection_per_database_file(self):
        # Runs may reach one database by different paths (a recorded one, a symlink).
        # Opening it again would read its header, and closing that descriptor drops the
        # first connection's locks (POSIX): a writer could then remove the WAL under it.
        path = self.opencode_replies(("ses_sample", self.now - 1000, dict(id="sample-model", providerID="sample")))
        alias = self.base / "alias.db"
        alias.symlink_to(path)
        cli = runpy.run_path(str(CLI))
        model = cli["opencode_model"]
        self.assertEqual([model("ses_sample", recorded=str(where)) for where in (path, alias)],
                         [("sample/sample-model", "default")] * 2)
        self.assertEqual(list(cli["OPENCODE_DBS"]), [os.path.realpath(path)])
        cli["OPENCODE_DBS"][os.path.realpath(path)].close()

    def test_opencode_database_is_only_read(self):
        # opencode is not running and its last reply is still in the WAL: a read-write
        # connection closing last would move it into the database and remove the WAL.
        source = self.base / "source/opencode.db"
        self.opencode_replies(path=source)
        writer = sqlite3.connect(str(source))
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("INSERT INTO session_message VALUES ('msg_w', 'ses_sample', 'assistant', 99, ?, 0, ?)",
                       (self.now - 1000, json.dumps(dict(model=dict(id="wal-model", providerID="sample")))))
        writer.commit()
        target = self.base / "home/.local/share/opencode"
        target.mkdir(parents=True)
        for name in ("opencode.db", "opencode.db-wal", "opencode.db-shm"):
            shutil.copyfile(source.parent / name, target / name)
        writer.close()
        self.opencode_record("oc-wal", state="running", exit_code=None, ended_at=None, model=None, effort=None)
        kept = {name: (target / name).read_bytes() for name in ("opencode.db", "opencode.db-wal")}
        self.assertEqual([(r["model"], r["effort"]) for r in self.data("ls")["runs"]], [("sample/wal-model", "default")])
        self.assertEqual({name: (target / name).read_bytes() for name in kept}, kept)

    def test_install_and_uninstall_three_hosts_isolated(self):
        fake_home = self.base / "install-home"
        (fake_home / ".claude/scripts").mkdir(parents=True)
        (fake_home / ".local/bin").mkdir(parents=True)
        (fake_home / ".gemini/config").mkdir(parents=True)
        (fake_home / ".codex").mkdir(parents=True)
        (fake_home / ".config/herdr-app/mods").mkdir(parents=True)
        # Pre-existing script + pre-existing ~/.local/bin symlink + pre-existing codex hooks.json.
        (fake_home / ".claude/scripts/codex-run").write_text("#!/bin/sh\necho orig\n")
        (fake_home / ".local/bin/codex-run").symlink_to(fake_home / ".claude/scripts/codex-run")
        (fake_home / ".codex/hooks.json").write_text('{"hooks":{"SessionStart":[],"SubagentStop":[]}}\n')

        # The user's own locale: bash 3.2 then reads a byte of "（" right after $name as part of it.
        env = dict(HOME=str(fake_home), PATH=os.environ["PATH"], LC_ALL="zh_CN.UTF-8")
        inst = self.invoke([str(ROOT / "install.sh")], env=env)
        self.assertEqual(inst.returncode, 0, inst.stderr)
        for name in ("codex-run", "agy-run", "claude-run", "agent-run"):
            self.assertEqual(os.readlink(fake_home / ".local/bin" / name), str(ROOT / "scripts" / name))
            self.assertEqual(os.readlink(fake_home / ".claude/scripts" / name), str(ROOT / "scripts" / name))
        self.assertEqual(os.readlink(fake_home / ".local/bin/agent-runs"), str(ROOT / "bin/agent-runs"))
        self.assertFalse((fake_home / ".local/bin/agent-runs-mcp").is_symlink())
        self.assertFalse((fake_home / ".claude.json").exists())
        self.assertTrue((fake_home / ".config/herdr-app/mods/agent-runs/main.js").is_file())
        self.assertTrue((fake_home / ".config/herdr-app/mods/agent-runs/icon.svg").is_file())
        agy_hooks = json.loads((fake_home / ".gemini/config/hooks.json").read_text())
        self.assertIn("agent-runs-monitor", agy_hooks)
        codex_hooks = json.loads((fake_home / ".codex/hooks.json").read_text())
        self.assertIn("codex-session-start", codex_hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"])

        # The MCP server is gone: what an earlier `install.sh --mcp` set up is removed (the link and
        # the three hosts' entries for it, nothing else), and the option is refused.
        mcp = str(fake_home / ".local/bin/agent-runs-mcp")
        (fake_home / ".local/bin/agent-runs-mcp").symlink_to(ROOT / "bin/agent-runs-mcp")
        (fake_home / ".claude.json").write_text(json.dumps(dict(numStartups=3, mcpServers={
            "agent-runs": dict(type="stdio", command=mcp, args=[]), "other": dict(command="other-mcp")})))
        (fake_home / ".gemini/config/mcp_config.json").write_text(json.dumps(dict(mcpServers={
            "agent-runs": dict(command=mcp, args=[])})))
        backup = fake_home / ".claude/scripts/.agent-runs-backup"
        (backup / "agy-mcp.json.absent").touch()
        (backup / "claude-mcp.json").write_text("{}")
        (fake_home / ".codex/config.toml").write_text(
            'model = "x"\n\n# BEGIN agent-runs-monitor MCP\n[mcp_servers.agent-runs]\n'
            'command = "%s"\nargs = []\n# END agent-runs-monitor MCP\n' % mcp)
        again = self.invoke([str(ROOT / "install.sh")], env=env)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertFalse((fake_home / ".local/bin/agent-runs-mcp").is_symlink())
        self.assertEqual(json.loads((fake_home / ".claude.json").read_text()),
                         dict(numStartups=3, mcpServers={"other": dict(command="other-mcp")}))
        self.assertFalse((fake_home / ".gemini/config/mcp_config.json").exists())
        self.assertEqual((fake_home / ".codex/config.toml").read_text(), 'model = "x"\n\n')
        self.assertEqual(sorted(p.name for p in backup.glob("*mcp*")), [])
        # Another server of the same name is the user's own: left alone, as is a Codex block
        # whose command was changed or whose end marker is missing.
        own = dict(mcpServers={"agent-runs": dict(command="/opt/agent-runs-mcp")})
        (fake_home / ".gemini/config/mcp_config.json").write_text(json.dumps(own))
        codex_own = ('# BEGIN agent-runs-monitor MCP\n[mcp_servers.agent-runs]\ncommand = "/opt/agent-runs-mcp"\n'
                     '# END agent-runs-monitor MCP\nmodel = "x"\n# BEGIN agent-runs-monitor MCP\n'
                     '[mcp_servers.agent-runs]\ncommand = "%s"\n' % mcp)
        (fake_home / ".codex/config.toml").write_text(codex_own)
        self.assertEqual(self.invoke([str(ROOT / "install.sh")], env=env).returncode, 0)
        self.assertEqual(json.loads((fake_home / ".gemini/config/mcp_config.json").read_text()), own)
        self.assertEqual((fake_home / ".codex/config.toml").read_text(), codex_own)
        self.assertEqual(self.invoke([str(ROOT / "install.sh"), "--mcp"], env=env).returncode, 2)

        uninst = self.invoke([str(ROOT / "install.sh"), "--uninstall"], env=env)
        self.assertEqual(uninst.returncode, 0, uninst.stderr)
        self.assertEqual((fake_home / ".claude/scripts/codex-run").read_text(), "#!/bin/sh\necho orig\n")
        self.assertEqual(os.readlink(fake_home / ".local/bin/codex-run"),
                         str(fake_home / ".claude/scripts/codex-run"))
        self.assertFalse((fake_home / ".local/bin/claude-run").exists())
        self.assertFalse((fake_home / ".local/bin/agent-runs").exists())
        self.assertEqual(json.loads((fake_home / ".claude.json").read_text()),
                         dict(numStartups=3, mcpServers={"other": dict(command="other-mcp")}))
        self.assertFalse((fake_home / ".config/herdr-app/mods/agent-runs").exists())
        self.assertFalse((fake_home / ".gemini/config/hooks.json").exists())
        self.assertEqual(json.loads((fake_home / ".codex/hooks.json").read_text()), {})

    def test_install_and_uninstall_respects_herdr_app_home(self):
        fake_home = self.base / "herdr-home-user"
        custom_herdr = self.base / "custom-herdr"
        default_mod = fake_home / ".config/herdr-app/mods/agent-runs"
        default_mod.mkdir(parents=True)
        (default_mod / "mod.json").write_text('{"title":"custom"}\n')
        (custom_herdr / "mods").mkdir(parents=True)
        env = dict(HOME=str(fake_home), HERDR_APP_HOME=str(custom_herdr), PATH=os.environ["PATH"])

        inst = self.invoke([str(ROOT / "install.sh")], env=env)
        self.assertEqual(inst.returncode, 0, inst.stderr)
        self.assertTrue((custom_herdr / "mods/agent-runs/main.js").is_file())
        self.assertEqual((default_mod / "mod.json").read_text(), '{"title":"custom"}\n')

        # Uninstalling from a shell without HERDR_APP_HOME still targets the installed custom home
        # and does not touch a different mod in the default home.
        env_no_herdr = dict(HOME=str(fake_home), PATH=os.environ["PATH"])
        uninst = self.invoke([str(ROOT / "install.sh"), "--uninstall"], env=env_no_herdr)
        self.assertEqual(uninst.returncode, 0, uninst.stderr)
        self.assertFalse((custom_herdr / "mods/agent-runs").exists())
        self.assertEqual((default_mod / "mod.json").read_text(), '{"title":"custom"}\n')

    def test_telemetry_codex_claude_and_agy_semantics(self):
        # Codex: input_tokens (30) already includes cached_input_tokens (10); duration 2.0s; output 11.
        self.external("codex-tel", "codex", started_at=self.now - 2000, ended_at=self.now)
        codex_tel = self.data("show", "codex-tel")["telemetry"]
        self.assertEqual(codex_tel, dict(duration_s=2.0, cache_hit_pct=33.3, output_tps=5.5))

        # agy: input (23) and cached (9) are separate -> total_in=32, hit=28.1%, output=8 / 2.0s = 4.0.
        self.external("agy-tel", "agy", started_at=self.now - 2000, ended_at=self.now)
        agy_tel = self.data("show", "agy-tel")["telemetry"]
        self.assertEqual(agy_tel, dict(duration_s=2.0, cache_hit_pct=28.1, output_tps=4.0))

        # Claude subagent: input (19) + cached (7) = 26 -> hit=26.9%.
        self.agent("sess-tel", "tel")
        claude_tel = self.data("show", "claude-tel")["telemetry"]
        self.assertEqual(claude_tel["cache_hit_pct"], 26.9)
        self.assertIsNotNone(claude_tel["duration_s"])

        # Sub-1s run suppresses noisy output_tps; missing tokens leaves both rates null.
        self.external("codex-fast", "codex", started_at=self.now - 500, ended_at=self.now)
        fast_tel = self.data("show", "codex-fast")["telemetry"]
        self.assertEqual(fast_tel, dict(duration_s=0.5, cache_hit_pct=33.3, output_tps=None))

        self.external("codex-empty", "codex", started_at=self.now - 5000, ended_at=self.now)
        (self.artifacts / "codex-empty/events.jsonl").write_text("")
        empty_tel = self.data("show", "codex-empty")["telemetry"]
        self.assertEqual(empty_tel, dict(duration_s=5.0, cache_hit_pct=None, output_tps=None))

    def test_thrashing_detection_across_engines_and_truncated_logs(self):
        # 1. External Codex >256 KiB log with 3 failing commands (interleaved with reasoning + trailing message),
        #    after a command that worked: the tail alone decides, ls does not read back.
        self.external("codex-thrash", "codex", state="running", exit_code=None, ended_at=None)
        filler = (json.dumps({"type": "noise", "text": "x" * 1000}) + "\n").encode() * 300
        codex_events = [
            {"type": "thread.started", "thread_id": "t-thrash"},
            {"type": "item.completed", "item": {"id": "c0", "type": "command_execution", "command": "ls", "exit_code": 0}},
            {"type": "item.started", "item": {"id": "c1", "type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'"}},
            {"type": "item.completed", "item": {"id": "c1", "type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'", "exit_code": 1}},
            {"type": "item.completed", "item": {"id": "r1", "type": "reasoning", "text": "retry"}},
            {"type": "item.started", "item": {"id": "c2", "type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'"}},
            {"type": "item.completed", "item": {"id": "c2", "type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'", "exit_code": 1}},
            {"type": "item.started", "item": {"id": "c3", "type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'"}},
            {"type": "item.completed", "item": {"id": "c3", "type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'", "exit_code": 2}},
            {"type": "item.completed", "item": {"id": "m1", "type": "agent_message", "text": "Still failing"}},
        ]
        (self.artifacts / "codex-thrash/events.jsonl").write_bytes(
            filler + ("\n".join(json.dumps(e) for e in codex_events) + "\n").encode())

        # 2. External agy >256 KiB log with 4 failing tool steps + trailing agent_response.
        self.external("agy-thrash", "agy", state="running", exit_code=None, ended_at=None)
        agy_events = [
            {"event": "step_update", "step_update": {"step_index": i, "step_type": "tool",
             "state": "ERROR", "tool_name": "run_command", "tool_info": {"command": "pytest -q"}}}
            for i in range(1, 5)
        ] + [
            {"event": "step_update", "step_update": {"step_index": 5, "step_type": "agent_response",
             "state": "ACTIVE", "text": "Investigating"}},
        ]
        (self.artifacts / "agy-thrash/events.jsonl").write_bytes(
            filler + ("\n".join(json.dumps(e) for e in agy_events) + "\n").encode())

        # 3. Live Claude subagent with 3 identical failing tool calls.
        self.session("s-thrash")
        claude_log = self.agent("s-thrash", "thrash", finished=False)
        claude_lines = []
        for idx in range(3):
            tid = "tu-%d" % idx
            claude_lines.append(json.dumps({"type": "assistant", "timestamp": "2026-12-03T01:00:0%dZ" % idx,
                                            "message": {"content": [{"type": "tool_use", "id": tid,
                                                                     "name": "Bash", "input": {"description": "run tests"}}]}}))
            claude_lines.append(json.dumps({"type": "user", "timestamp": "2026-12-03T01:00:0%dZ" % idx,
                                            "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                                                     "is_error": True, "content": "fail"}]}}))
        claude_log.write_text("\n".join(claude_lines) + "\n")

        # 4. Live Codex subagent with 3 identical failing commandExecution items.
        self.put("sessions", "codex-host-t", dict(
            schema=1, host="codex", session_id="codex-host-t", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t3",
            started_at=self.now - 10000, updated_at=self.now))
        state, history = self.make_codex_dbs()
        now_s = self.now // 1000
        state.executemany("INSERT INTO threads VALUES (" + ",".join("?" * 21) + ")", [
            ("codex-host-t", "", now_s - 60, now_s, "cli", "openai", str(self.work), "Main", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "max", None, self.now - 60000, self.now, "user", "codex_cli_rs"),
            ("sub-thrash", "", now_s - 20, now_s, "subagent", "openai", str(self.work), "Looping", "{}", "never",
             0, "", "Loop", "worker", "gpt-6.2-sol", "high", None, self.now - 20000, self.now, "subagent", "codex_cli_rs"),
        ])
        state.execute("INSERT INTO thread_spawn_edges VALUES (?, ?, ?)", ("codex-host-t", "sub-thrash", "open"))
        state.commit()
        state.close()
        history.execute("INSERT INTO thread_turns VALUES (" + ",".join("?" * 10) + ")",
                        ("sub-thrash", "turn-1", 1, "inProgress", None, now_s - 20, None, None, None, None))
        history.executemany("INSERT INTO thread_items VALUES (" + ",".join("?" * 9) + ")", [
            ("sub-thrash", "turn-1", "cmd-%d" % i, i + 1, self.now - 5000 + i * 500,
             json.dumps({"command": "cargo test", "status": "completed", "exitCode": 1}),
             "commandExecution", self.now - 5000 + i * 500, self.now - 4800 + i * 500)
            for i in range(3)
        ])
        history.commit()
        history.close()

        # 5. Live agy subagent with 3 identical failing read_file calls.
        self.put("sessions", "agy-host-t", dict(
            schema=1, host="agy", session_id="agy-host-t", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t5",
            started_at=self.now - 10000, updated_at=self.now))
        con = self.make_agy_db()
        recent_iso = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime(self.now / 1000))
        con.execute("INSERT INTO conversation_summaries VALUES (" + ",".join("?" * 14) + ")",
                    ("agy-loop", "Looping agy", "", 6, recent_iso, json.dumps(["file://" + str(self.work)]),
                     "CASCADE_RUN_STATUS_RUNNING", "", "p", "research", "agy-host-t", 1, 1, 0))
        con.commit()
        con.close()
        tdir = self.agy_home / "brain/agy-loop/.system_generated/logs"
        tdir.mkdir(parents=True)
        agy_sub_lines = []
        for idx in range(3):
            agy_sub_lines.append(json.dumps({
                "step_index": idx * 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "created_at": "2026-12-03T01:00:0%dZ" % idx,
                "tool_calls": [{"name": "read_file", "args": {"Path": '"/missing.txt"'}}]}))
            agy_sub_lines.append(json.dumps({
                "step_index": idx * 2 + 1, "source": "MODEL", "type": "GENERIC", "status": "ERROR",
                "created_at": "2026-12-03T01:00:0%dZ" % idx, "content": "not found"}))
        (tdir / "transcript.jsonl").write_text("\n".join(agy_sub_lines) + "\n")

        # 6. Negative controls: only 2 errors, 3 distinct errors, 3 Reconnecting errors, and finished run.
        self.external("codex-two", "codex", state="running", exit_code=None, ended_at=None)
        (self.artifacts / "codex-two/events.jsonl").write_text("\n".join(json.dumps(e) for e in codex_events[1:6]) + "\n")
        self.external("codex-diff", "codex", state="running", exit_code=None, ended_at=None)
        (self.artifacts / "codex-diff/events.jsonl").write_text("\n".join(json.dumps({
            "type": "item.completed", "item": {"id": "d%d" % i, "type": "command_execution",
                                               "command": "cmd-%d" % i, "exit_code": 1}
        }) for i in range(3)) + "\n")
        self.external("codex-reconn", "codex", state="running", exit_code=None, ended_at=None)
        (self.artifacts / "codex-reconn/events.jsonl").write_text("\n".join(json.dumps({
            "type": "error", "message": "Reconnecting... %d/5" % (i + 1)
        }) for i in range(3)) + "\n")
        self.external("codex-done-err", "codex", state="done", exit_code=0)
        (self.artifacts / "codex-done-err/events.jsonl").write_text(
            "\n".join(json.dumps(e) for e in codex_events) + "\n")

        by_id = {r["id"]: r for r in self.data("ls")["runs"]}
        expected = {
            "codex-thrash": "连续 3 次重复失败：pytest -q",
            "agy-thrash": "连续 4 次重复失败：run_command pytest -q",
            "claude-thrash": "连续 3 次重复失败：Bash run tests",
            "codex-sub-sub-thrash": "连续 3 次重复失败：cargo test",
            "agy-sub-agy-loop": "连续 3 次重复失败：read_file /missing.txt",
        }
        for rid, reason in expected.items():
            with self.subTest(run=rid):
                self.assertEqual((by_id[rid]["state"], by_id[rid]["state_reason"]), ("stalled", reason))
                detail = self.data("show", rid)
                self.assertEqual((detail["state"], detail["state_reason"]), ("stalled", reason))
                ignore = {"steps"} if rid == "codex-thrash" else set()
                self.assertEqual({k: detail[k] for k in SUMMARY - ignore}, {k: by_id[rid][k] for k in SUMMARY - ignore})
        self.assertIsNone(by_id["codex-thrash"]["steps"])
        self.assertEqual(self.data("show", "codex-thrash")["steps"], 6)
        # show --events 2 on live Codex subagent must still detect thrashing consistently.
        short = self.data("show", "codex-sub-sub-thrash", "--events", "2")
        self.assertEqual((short["state"], short["state_reason"]), ("stalled", expected["codex-sub-sub-thrash"]))

        self.assertEqual(by_id["codex-two"]["state"], "running")
        self.assertEqual(by_id["codex-diff"]["state"], "running")
        self.assertEqual(by_id["codex-reconn"]["state"], "reconnecting")
        self.assertEqual(by_id["codex-done-err"]["state"], "done")

    def test_repeated_failures_in_long_transcripts_agree_between_ls_and_show(self):
        # Transcripts past the 256 KiB tail budget: ls reads only the tail, show reads it all.
        # The failures each return about 100 KiB, so the first tail holds only two of them.
        big = "fail " + "y" * 100 * 1024
        def claude_pair(tid, name, error, content, description="run tests"):
            return [{"type": "assistant", "timestamp": "2026-12-03T01:00:00Z",
                     "message": {"content": [{"type": "tool_use", "id": tid, "name": name,
                                              "input": {"description": description, "file_path": "/f"}}]}},
                    {"type": "user", "timestamp": "2026-12-03T01:00:01Z",
                     "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                              "is_error": error, "content": content}]}}]

        earlier = [e for i in range(150) for e in claude_pair("ok-%d" % i, "Read", False, "x" * 2000)]
        failing = [e for i in range(3) for e in claude_pair("bad-%d" % i, "Bash", True, big)]
        # Same failures, each followed by a successful edit: not a loop.
        mixed = [e for i in range(3) for e in claude_pair("bad-%d" % i, "Bash", True, "fail")
                 + claude_pair("edit-%d" % i, "Edit", False, "ok", "fix")]

        self.session("s-long")
        logs = {}
        for ident, events in (("loop", earlier + failing), ("mixed", earlier + mixed)):
            log = logs[ident] = self.agent("s-long", ident, finished=False)
            log.write_text("".join(json.dumps(e) + "\n" for e in events))
            self.assertGreater(log.stat().st_size, 256 * 1024)

        self.external("claude-ext-loop", "claude", state="running", exit_code=None, ended_at=None)
        init = {"type": "system", "subtype": "init", "session_id": "ext-session", "model": "claude-sample"}
        stream = [init] + [dict(e, session_id="ext-session") for e in earlier + failing]
        (self.artifacts / "claude-ext-loop/events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
        # Ended already: repeated failures cannot change its state, so ls keeps to the tail.
        self.external("claude-ext-ended", "claude", state="failed", exit_code=1)
        (self.artifacts / "claude-ext-ended/events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))

        self.put("sessions", "agy-host-long", dict(
            schema=1, host="agy", session_id="agy-host-long", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t5",
            started_at=self.now - 10000, updated_at=self.now))
        con = self.make_agy_db()
        recent_iso = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime(self.now / 1000))
        con.execute("INSERT INTO conversation_summaries VALUES (" + ",".join("?" * 14) + ")",
                    ("agy-long", "", "", 6, recent_iso, json.dumps(["file://" + str(self.work)]),
                     "CASCADE_RUN_STATUS_RUNNING", "", "p", "research", "agy-host-long", 1, 1, 0))
        con.commit()
        con.close()
        tdir = self.agy_home / "brain/agy-long/.system_generated/logs"
        tdir.mkdir(parents=True)
        lines = [{"type": "USER_INPUT", "created_at": "2026-12-03T00:59:00Z",
                  "content": "<USER_REQUEST>Find the bug</USER_REQUEST>"}]
        for idx in range(150):
            lines.append({"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T01:00:00Z",
                          "tool_calls": [{"name": "view_file", "args": {"Path": '"/f%d"' % idx}}]})
            lines.append({"type": "GENERIC", "status": "DONE", "created_at": "2026-12-03T01:00:00Z",
                          "content": "x" * 2000})
        lines.append({"type": "USER_INPUT", "created_at": "2026-12-03T01:00:00Z", "content": "Keep going"})
        for idx in range(3):
            lines.append({"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T01:00:01Z",
                          "tool_calls": [{"name": "read_file", "args": {"Path": '"/missing.txt"'}}]})
            lines.append({"type": "GENERIC", "status": "ERROR", "created_at": "2026-12-03T01:00:01Z",
                          "content": "not found " + big})
        transcript = tdir / "transcript.jsonl"
        transcript.write_text("".join(json.dumps(e) + "\n" for e in lines))
        self.assertGreater(transcript.stat().st_size, 256 * 1024)

        listed = {r["id"]: r for r in self.data("ls")["runs"]}
        expected = {
            "claude-loop": ("stalled", "连续 3 次重复失败：Bash run tests"),
            "claude-mixed": ("running", None),
            "claude-ext-loop": ("stalled", "连续 3 次重复失败：Bash run tests"),
            "agy-sub-agy-long": ("stalled", "连续 3 次重复失败：read_file /missing.txt"),
        }
        for rid, outcome in expected.items():
            with self.subTest(run=rid):
                shown = self.data("show", rid)
                for run in (listed[rid], shown):
                    self.assertEqual((run["state"], run["state_reason"]), outcome)
                self.assertEqual(listed[rid]["current"], shown["current"])
                self.assertEqual(listed[rid]["title"], shown["title"])
        # No title in the database: both take it from the brief on the first line.
        self.assertEqual(listed["agy-sub-agy-long"]["title"], "Find the bug")
        self.assertIsNotNone(listed["claude-ext-loop"]["steps"])
        self.assertIsNone(listed["claude-ext-ended"]["steps"])
        self.assertEqual(listed["claude-ext-ended"]["state"], "failed")
        # The mixed run is judged from the tail alone, which lacks the first timestamp:
        # ls dates it by the file's creation.
        if hasattr(logs["mixed"].stat(), "st_birthtime"):
            self.assertEqual(listed["claude-mixed"]["started_at"], int(logs["mixed"].stat().st_birthtime * 1000))

    def put_codex_and_agy_subagents(self):
        """One Codex and one agy subagent run, titled "Before"; returns each database
        with an update that retitles its run "From the WAL"."""
        for host, sid, terminal in (("codex", "codex-host-r", "t3"), ("agy", "agy-host-r", "t5")):
            self.put("sessions", sid, dict(schema=1, host=host, session_id=sid, cwd=str(self.work), pid=os.getpid(),
                                           lstart=LSTART, hc_terminal=terminal, started_at=self.now - 10000,
                                           updated_at=self.now))
        state, history = self.make_codex_dbs()
        history.close()
        now_s = self.now // 1000
        state.executemany("INSERT INTO threads VALUES (" + ",".join("?" * 21) + ")", [
            ("codex-host-r", "", now_s - 60, now_s, "cli", "openai", str(self.work), "Main", "{}", "never",
             0, "", None, None, "gpt-6.2-astra", "max", None, self.now - 60000, self.now, "user", "codex_cli_rs"),
            ("sub-r", "", now_s - 20, now_s, "subagent", "openai", str(self.work), "Before", "{}", "never",
             0, "", None, "worker", "gpt-6.2-sol", "high", None, self.now - 20000, self.now, "subagent", "codex_cli_rs"),
        ])
        state.execute("INSERT INTO thread_spawn_edges VALUES (?, ?, ?)", ("codex-host-r", "sub-r", "open"))
        state.commit()
        state.close()
        con = self.make_agy_db()
        recent_iso = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime(self.now / 1000))
        con.execute("INSERT INTO conversation_summaries VALUES (" + ",".join("?" * 14) + ")",
                    ("agy-r", "Before", "", 2, recent_iso, json.dumps(["file://" + str(self.work)]),
                     "CASCADE_RUN_STATUS_IDLE", "", "p", "research", "agy-host-r", 1, 0, 0))
        con.commit()
        con.close()
        databases = {self.codex_home / "state_5.sqlite": "UPDATE threads SET title = 'From the WAL' WHERE id = 'sub-r'",
                     self.agy_home / "conversation_summaries.db":
                         "UPDATE conversation_summaries SET title = 'From the WAL' WHERE conversation_id = 'agy-r'"}
        return databases

    def test_codex_and_agy_databases_are_only_read(self):
        # Codex and agy are not running and their last change is still in the WAL: a
        # read-write connection closing last would move it into the database and remove the WAL.
        databases = self.put_codex_and_agy_subagents()
        saved = self.base / "saved"
        saved.mkdir()
        for path, update in databases.items():
            writer = sqlite3.connect(str(path))
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute(update)
            writer.commit()
            for suffix in ("", "-wal", "-shm"):
                shutil.copyfile(str(path) + suffix, saved / (path.name + suffix))
            writer.close()  # checkpoints and removes the WAL: put back the state it was in
            for suffix in ("", "-wal", "-shm"):
                shutil.copyfile(saved / (path.name + suffix), str(path) + suffix)
        kept = {Path(str(path) + suffix): Path(str(path) + suffix).read_bytes()
                for path in databases for suffix in ("", "-wal")}
        listed = self.data("ls")
        self.assertEqual(listed["warnings"], [])
        self.assertEqual(sorted((r["kind"], r["title"]) for r in listed["runs"]),
                         [("agy", "From the WAL"), ("codex", "From the WAL")])
        self.assertEqual({path: path.read_bytes() for path in kept}, kept)

    def test_wal_databases_their_tools_closed_are_read_with_an_empty_wal(self):
        # A tool that closes its WAL database cleanly (agy does) removes the -wal and
        # -shm files. macOS's own SQLite (3.51, the python3 the Herdr panel runs) then
        # failed to open it read-only ("unable to open database file"): a read-only
        # connection cannot make the -wal file, which later builds make, empty, themselves.
        databases = self.put_codex_and_agy_subagents()
        # opencode's database may be given as a symlink (OPENCODE_DB): SQLite uses the
        # target's -wal.
        agy_db = self.agy_home / "conversation_summaries.db"
        target = self.base / "elsewhere" / "agy.db"
        target.parent.mkdir()
        agy_db.rename(target)
        agy_db.symlink_to(target)
        for path, update in databases.items():
            writer = sqlite3.connect(str(path))
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute(update)
            writer.commit()
            writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            writer.close()
            for suffix in ("-wal", "-shm"):  # macOS's SQLite keeps them; agy's does not
                Path(os.path.realpath(path) + suffix).unlink(missing_ok=True)
        real = [Path(os.path.realpath(path)) for path in databases]
        kept = {path: path.read_bytes() for path in real}
        listed = self.data("ls")
        self.assertEqual(listed["warnings"], [])
        self.assertEqual(sorted((r["kind"], r["title"]) for r in listed["runs"]),
                         [("agy", "From the WAL"), ("codex", "From the WAL")])
        self.assertEqual({path: path.read_bytes() for path in real}, kept)
        for path in real:
            self.assertEqual(Path(str(path) + "-wal").read_bytes(), b"")
        self.assertFalse(Path(str(agy_db) + "-wal").exists())

    def test_unreadable_subagent_databases_only_drop_their_own_runs(self):
        # A Codex or agy upgrade that changes their database layout.
        self.codex_home.mkdir()
        self.agy_home.mkdir()
        for path in (self.codex_home / "state_5.sqlite", self.agy_home / "conversation_summaries.db"):
            con = sqlite3.connect(str(path))
            con.execute("CREATE TABLE renamed (x)")
            con.commit()
            con.close()
        self.external("codex-ok")
        result = self.data("ls")
        self.assertEqual([r["id"] for r in result["runs"]], ["codex-ok"])
        self.assertEqual(result["warnings"], ["Codex 子代理读取失败：no such table: thread_spawn_edges",
                                              "Gemini 子代理读取失败：no such table: conversation_summaries"])
        text = self.cli("ls")
        self.assertEqual(text.returncode, 0)
        self.assertIn("agent-runs: Codex 子代理读取失败", text.stderr)
        self.assertIn("codex-ok", text.stdout)
        # The run asked for may be in the unreadable source: not "no such run" (exit 3).
        missing = self.cli("show", "codex-sub-anything", "--json")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("Codex 子代理读取失败", missing.stderr)

    def test_a_home_the_user_cannot_enter_only_drops_its_own_runs(self):
        locked = self.base / "locked"
        locked.mkdir()
        env = dict(self.env, CODEX_HOME=str(locked / "codex"), ANTIGRAVITY_APP_DATA_DIR=str(locked / "agy"))
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        self.external("codex-ok")
        # A run of a session nobody registered: its Gemini presence lock is looked up too.
        self.external("codex-ghost", parent_host="agy", parent_session="ghost", started_at=self.now - 5000)
        listing = self.cli("ls", "--json", env=env)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        result = json.loads(listing.stdout)
        self.assertEqual(sorted(r["id"] for r in result["runs"]), ["codex-ghost", "codex-ok"])
        self.assertEqual([w.split("：")[0] for w in result["warnings"]], ["Codex 子代理读取失败", "Gemini 子代理读取失败"])
        self.assertIn("Permission denied", result["warnings"][0])
        self.assertEqual(self.cli("show", "codex-sub-anything", env=env).returncode, 1)

    def test_stop_command_graceful_force_safety_and_errors(self):
        # 1. Graceful stop of a live codex-run wrapper via SIGTERM.
        gate = self.base / "stop-gate"
        siglog = self.base / "siglog"
        env = dict(self.env, STUB_GATE=str(gate), STUB_SIGNAL_LOG=str(siglog))
        proc = subprocess.Popen([str(self.tools / "codex-run"), "-C", str(self.work), "Hold run"],
                                cwd=self.work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def cleanup_proc():
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            proc.stdout.close()
            proc.stderr.close()
        self.addCleanup(cleanup_proc)
        deadline = time.monotonic() + 5.0
        run_id = None
        while time.monotonic() < deadline:
            files = list((self.registry / "runs").glob("codex-*.json")) if (self.registry / "runs").exists() else []
            if files:
                rec = json.loads(files[0].read_text())
                if rec.get("child_pid"):
                    run_id = rec["run_id"]
                    break
            time.sleep(0.02)
        self.assertIsNotNone(run_id, "codex-run did not register child_pid")
        res = self.cli("stop", run_id, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual((payload["stopped"], payload["state"], payload["signal"]), (True, "killed", "TERM"))
        self.assertEqual(proc.wait(timeout=5), 143)
        self.assertEqual(siglog.read_text(), "SIGTERM")

        # 2. SIGTERM timeout (exit 1) followed by --force --timeout 0 (SIGKILL + registry update).
        stubborn = subprocess.Popen(
            [sys.executable, "-c",
             "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
             "while True: time.sleep(1)"],
            start_new_session=True)
        self.addCleanup(lambda: stubborn.kill() if stubborn.poll() is None else None)
        self.external("codex-stubborn", "codex", state="running", exit_code=None, ended_at=None,
                      wrapper_pid=stubborn.pid, wrapper_lstart=LSTART, pgid=os.getpgid(stubborn.pid), child_pid=None)
        timed_out = self.cli("stop", "codex-stubborn", "--timeout", "0", "--json")
        self.assertEqual(timed_out.returncode, 1)
        t_data = json.loads(timed_out.stdout)
        self.assertEqual((t_data["stopped"], t_data["state"], t_data["signal"]), (False, "running", "TERM"))
        self.assertIsNone(stubborn.poll())

        forced = self.cli("stop", "codex-stubborn", "--force", "--timeout", "0", "--json")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        f_data = json.loads(forced.stdout)
        self.assertEqual((f_data["stopped"], f_data["state"], f_data["signal"]), (True, "killed", "KILL"))
        self.assertEqual(stubborn.wait(timeout=5), -signal.SIGKILL)
        detail = self.data("show", "codex-stubborn")
        self.assertEqual((detail["state"], detail["state_reason"], detail["exit_code"]), ("killed", "收到 SIGKILL", 137))

        # 3. PID reuse safety (mismatched lstart must not signal current process).
        self.external("codex-reused", "codex", state="running", exit_code=None, ended_at=None,
                      wrapper_pid=os.getpid(), wrapper_lstart="Mon Jan  1 00:00:00 2020")
        reused = self.cli("stop", "codex-reused", "--force", "--timeout", "0", "--json")
        self.assertEqual(reused.returncode, 0)
        self.assertEqual((json.loads(reused.stdout)["stopped"], json.loads(reused.stdout)["state"]), (False, "orphaned"))

        # 4. Already-finished external run -> exit 0, stopped=False.
        self.external("codex-finished", "codex", state="done", exit_code=0)
        done_res = self.cli("stop", "codex-finished", "--json")
        self.assertEqual(done_res.returncode, 0)
        self.assertEqual((json.loads(done_res.stdout)["stopped"], json.loads(done_res.stdout)["state"]), (False, "done"))

        # 5. Built-in subagent -> exit 2; missing / invalid id -> exit 3.
        self.agent("s-stop", "sub1", finished=False)
        sub_res = self.cli("stop", "claude-sub1", "--json")
        self.assertEqual(sub_res.returncode, 2)
        self.assertFalse(json.loads(sub_res.stdout)["stopped"])
        sub_txt = self.cli("stop", "claude-sub1")
        self.assertEqual(sub_txt.returncode, 2)
        self.assertIn("内置子代理", sub_txt.stderr)

        for bad in ("missing-run-id", "../escape"):
            miss = self.cli("stop", bad, "--json")
            self.assertEqual(miss.returncode, 3)
            self.assertFalse(json.loads(miss.stdout)["stopped"])

    def start_held_codex_run(self, **env):
        gate = self.base / "hold-gate"
        # Its agent waits on the gate: opening it at the end lets the agent finish if still there.
        self.addCleanup(gate.touch)
        proc = subprocess.Popen([str(self.tools / "codex-run"), "-C", str(self.work), "Hold run"],
                                cwd=self.work, env=dict(self.env, STUB_GATE=str(gate), **env),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait(timeout=5)))
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            for path in (self.registry / "runs").glob("codex-*.json"):
                record = json.loads(path.read_text())
                if record.get("child_pid"):
                    return proc, record
            time.sleep(0.02)
        self.fail("codex-run did not register child_pid")

    def children_of(self, pid):
        ps = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True)
        rows = (line.split(None, 2) for line in ps.stdout.splitlines())
        return {int(row[0]): row[2] for row in rows if int(row[1]) == pid}

    def assertGone(self, *pids):
        deadline = time.monotonic() + 3.0
        for pid in pids:
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                self.assertLess(time.monotonic(), deadline, "process %d still running" % pid)
                time.sleep(0.02)

    def test_force_stop_kills_the_whole_tree(self):
        grandchild_file = self.base / "grandchild.pid"
        proc, record = self.start_held_codex_run(STUB_IGNORE_TERM="1", STUB_GRANDCHILD=str(grandchild_file))
        deadline = time.monotonic() + 5.0
        while not grandchild_file.exists():
            self.assertLess(time.monotonic(), deadline, "the agent did not start its own process")
            time.sleep(0.02)
        grandchild = int(grandchild_file.read_text())
        self.addCleanup(lambda: subprocess.run(["kill", "-9", str(grandchild)], stderr=subprocess.DEVNULL))
        stamper = [pid for pid, command in self.children_of(proc.pid).items() if "perl" in command]
        self.assertEqual(len(stamper), 1)

        result = self.cli("stop", record["run_id"], "--force", "--timeout", "0", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["state"], "killed")
        self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
        self.assertGone(record["child_pid"], grandchild, stamper[0])

    def test_force_stop_kills_processes_started_during_the_stop(self):
        workers = self.base / "workers.pid"
        proc, record = self.start_held_codex_run(STUB_IGNORE_TERM="1", STUB_FORKER=str(workers))
        deadline = time.monotonic() + 5.0
        while not workers.exists():
            self.assertLess(time.monotonic(), deadline, "the agent did not start its workers")
            time.sleep(0.02)
        self.addCleanup(lambda: [subprocess.run(["kill", "-9", pid], stderr=subprocess.DEVNULL)
                                 for pid in workers.read_text().split()])

        result = self.cli("stop", record["run_id"], "--force", "--timeout", "0", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
        started = [int(pid) for pid in workers.read_text().split()]
        self.assertGreater(len(started), 1)
        self.assertGone(record["child_pid"], *started)

    def test_force_stop_from_inside_the_run_is_refused(self):
        out = self.base / "inside.json"
        script = ('id=$(basename "$AGENT_RUNS_REGISTRY"/runs/codex-*.json .json); '
                  '%s %s stop "$id" --force --timeout 0 --json > "$1.tmp"; echo "$?" >> "$1.tmp"; mv "$1.tmp" "$1"'
                  % (sys.executable, CLI))
        proc, record = self.start_held_codex_run(STUB_SHELL='set -- "%s"; %s' % (out, script))
        deadline = time.monotonic() + 5.0
        while not out.exists():
            self.assertLess(time.monotonic(), deadline, "the stop from inside did not return")
            time.sleep(0.02)
        reply, code = out.read_text().splitlines()
        self.assertEqual((json.loads(reply)["message"], code), ("不能在这个 run 自己的进程树里强制停止它", "1"))
        states = subprocess.run(["/bin/ps", "-o", "stat=", "-p", "%d,%d" % (proc.pid, record["child_pid"])],
                                capture_output=True, text=True).stdout.split()
        self.assertEqual(len(states), 2)
        self.assertFalse(any("T" in state for state in states), states)
        self.assertIsNone(proc.poll())

    def test_timestamp_helper_stops_when_the_wrapper_is_killed(self):
        proc, record = self.start_held_codex_run()
        self.addCleanup(lambda: subprocess.run(["kill", "-9", str(record["child_pid"])], stderr=subprocess.DEVNULL))
        stamper = [pid for pid, command in self.children_of(proc.pid).items() if "perl" in command]
        self.assertEqual(len(stamper), 1)
        proc.send_signal(signal.SIGKILL)
        self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
        self.assertGone(stamper[0])

    def test_session_switching_active_resolution_and_external_hook_guard(self):
        # 1. Same process (pid, lstart, hc_terminal) switches from s1 (with a run) to empty s2.
        self.session("s1", terminal="t1", started_at=self.now - 10000, updated_at=self.now - 5000)
        self.external("run-s1", claude_session="s1", hc_terminal="t1")
        self.session("s2", terminal="t1", started_at=self.now - 2000, updated_at=self.now - 1000)
        by_sid = {s["session_id"]: s for s in self.data("ls")["sessions"]}
        self.assertEqual((by_sid["s1"]["alive"], by_sid["s1"]["active"]), (False, False))
        self.assertEqual((by_sid["s2"]["alive"], by_sid["s2"]["active"]), (True, True))

        # 2. Resuming s1 makes s1 newer -> s1 becomes alive+active, empty s2 drops out, represented s2 is alive=False, active=False.
        self.session("s1", terminal="t1", started_at=self.now - 10000, updated_at=self.now)
        by_sid = {s["session_id"]: s for s in self.data("ls")["sessions"]}
        self.assertEqual((by_sid["s1"]["alive"], by_sid["s1"]["active"]), (True, True))
        self.assertNotIn("s2", by_sid)
        self.external("run-s2", claude_session="s2", hc_terminal="t1")
        by_sid = {s["session_id"]: s for s in self.data("ls")["sessions"]}
        self.assertEqual((by_sid["s2"]["alive"], by_sid["s2"]["active"]), (False, False))

        # 3. Pre-hook agy session with presence lock + same-terminal active tiebreak vs registered session.
        con = self.make_agy_db()
        recent_iso = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime(self.now / 1000))
        con.execute("INSERT INTO conversation_summaries VALUES (" + ",".join("?" * 14) + ")",
                    ("agy-lock-cid", "Locked task", "", 1, recent_iso,
                     json.dumps(["file://" + str(self.work)]),
                     "CASCADE_RUN_STATUS_RUNNING", "", "p", "research",
                     "agy-unreg-root", 1, 1, 0))
        con.commit()
        con.close()
        presence = self.agy_home / "presence"
        presence.mkdir(parents=True, exist_ok=True)
        lock_path = presence / "agy-unreg-root.lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
        self.addCleanup(lambda: os.close(fd))
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.session("other-t9", terminal="t9", started_at=self.now - 20000, updated_at=self.now - 15000)
        self.external("run-other-t9", claude_session="other-t9", hc_terminal="t9")

        # Keep last_event older than other-t9? No, synthetic agy picks max(last_event_at, started_at) >= now.
        # Because agy-unreg-root has no runs except agy-sub (which checks presence_locked), let's make sure
        # agy-unreg-root is synthesized with updated_at > other-t9 and terminal=None vs t1.
        # Better yet, tiebreak on terminal t2 between synthetic agy-ext and registered other-t2:
        by_sid = {s["session_id"]: s for s in self.data("ls")["sessions"]}
        self.assertIn("agy-unreg-root", by_sid)
        self.assertEqual((by_sid["agy-unreg-root"]["host"],
                          by_sid["agy-unreg-root"]["alive"],
                          by_sid["agy-unreg-root"]["active"]), ("agy", True, True))

        # Two distinct live sessions on the same terminal (t9 via TEST_PS_TERMINAL or explicit terminal):
        # Register an interactive agy session on t9 older than a second live session on t9 -> only newest active.
        subproc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        self.addCleanup(lambda: (subproc.kill() if subproc.poll() is None else None, subproc.wait()))
        self.put("sessions", "codex-older-t9", dict(
            schema=1, host="codex", session_id="codex-older-t9", cwd=str(self.work),
            pid=subproc.pid, lstart=LSTART, hc_terminal="t9",
            started_at=self.now - 50000, updated_at=self.now - 50000))
        self.external("run-older-t9", claude_session="codex-older-t9", hc_terminal="t9")
        by_sid = {s["session_id"]: s for s in self.data("ls")["sessions"]}
        self.assertEqual((by_sid["codex-older-t9"]["alive"], by_sid["codex-older-t9"]["active"]), (True, False))
        self.assertEqual((by_sid["other-t9"]["alive"], by_sid["other-t9"]["active"]), (True, True))

        # Unlocking agy presence file removes synthetic active session once unlocked (no fallback liveness).
        fcntl.flock(fd, fcntl.LOCK_UN)
        by_sid = {s["session_id"]: s for s in self.data("ls")["sessions"]}
        self.assertNotIn("agy-unreg-root", by_sid)

        # 4. AGENT_RUNS_EXTERNAL=1 skips writing session files while honoring stdout contract.
        ext_env = dict(self.env, AGENT_RUNS_EXTERNAL="1")
        r_claude = self.cli("hook", "session-start", env=ext_env,
                            stdin=json.dumps(dict(session_id="ext-claude", transcript_path=str(self.base / "c.jsonl"),
                                                  cwd=str(self.work), source="startup")))
        self.assertEqual((r_claude.returncode, r_claude.stdout), (0, ""))
        r_agy = self.cli("hook", "agy-session-start", env=ext_env,
                         stdin=json.dumps(dict(conversationId="ext-agy", cwd=str(self.work))))
        self.assertEqual((r_agy.returncode, r_agy.stdout.strip()), (0, "{}"))
        r_codex = self.cli("hook", "codex-session-start", env=ext_env,
                           stdin=json.dumps(dict(session_id="ext-codex", cwd=str(self.work), source="exec")))
        self.assertEqual((r_codex.returncode, r_codex.stdout), (0, ""))
        for ext_id in ("ext-claude", "ext-agy", "ext-codex"):
            self.assertFalse((self.registry / "sessions" / (ext_id + ".json")).exists())

    def test_terminal_resume_commands_for_sessions_and_runs(self):
        qwork = shlex.quote(str(self.work))
        # Host sessions across all three engines, plus empty cwd and dash-prefixed id.
        self.session("claude-main", terminal="t1")
        self.put("sessions", "codex-main", dict(
            schema=1, host="codex", session_id="codex-main", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t2",
            started_at=self.now - 4000, updated_at=self.now - 4000))
        self.put("sessions", "agy-nocwd", dict(
            schema=1, host="agy", session_id="agy-nocwd", cwd="",
            pid=os.getpid(), lstart=LSTART, hc_terminal="t3",
            started_at=self.now - 3000, updated_at=self.now - 3000))
        self.put("sessions", "-dash-codex", dict(
            schema=1, host="codex", session_id="-dash-codex", cwd=str(self.work),
            pid=os.getpid(), lstart=LSTART, hc_terminal="t4",
            started_at=self.now - 2000, updated_at=self.now - 2000))
        self.put("sessions", "-dash-claude", dict(
            schema=1, host="claude", session_id="-dash-claude", cwd="",
            pid=os.getpid(), lstart=LSTART, hc_terminal="t5",
            started_at=self.now - 1000, updated_at=self.now - 1000))

        # External runs: claude-run, pending codex without session yet, superseded run,
        # explicit terminal_resume template, explicit null, pre-upgrade opencode (no command guessed), legacy custom opencode, malformed.
        self.external("claude-ext", kind="claude", mode="auto", sandbox=None,
                      model=None, result_status="success")
        pending = self.external("codex-pending", kind="codex", state="running", ended_at=None, exit_code=None)
        (Path(pending["run_dir"]) / "events.jsonl").write_text("")
        reused = self.artifacts / "reused-dir"
        reused.mkdir()
        self.put("runs", "codex-old", dict(
            schema=1, run_id="codex-old", kind="codex", mode="exec", title="Old", state="done",
            model="m", effort="max", sandbox="workspace-write", workdir=str(self.work),
            run_dir=str(reused), review_target=None, resume_of=None,
            wrapper_pid=DEAD_PID, wrapper_lstart=LSTART, pgid=1, child_pid=None,
            started_at=self.now - 9000, ended_at=self.now - 8000, exit_code=0, signal=None,
            external_session="thread-old", claude_session=None, claude_pid=None, hc_terminal=None))
        (reused / "events.jsonl").write_bytes((FIXTURES / "codex.jsonl").read_bytes())
        (reused / "final.md").write_text("New result.")
        self.put("runs", "codex-new", dict(
            schema=1, run_id="codex-new", kind="codex", mode="exec", title="New", state="done",
            model="m", effort="max", sandbox="workspace-write", workdir=str(self.work),
            run_dir=str(reused), review_target=None, resume_of=None,
            wrapper_pid=DEAD_PID, wrapper_lstart=LSTART, pgid=1, child_pid=None,
            started_at=self.now - 7000, ended_at=self.now - 6000, exit_code=0, signal=None,
            external_session="thread-new", claude_session=None, claude_pid=None, hc_terminal=None))

        self.external("custom-tpl", kind="mycli", fixture="opencode.jsonl",
                      parser="opencode", resumable=False, terminal_resume=["mycli", "attach", "--id={}"])
        self.external("opencode-explicit-null", kind="opencode", fixture="opencode.jsonl",
                      parser="opencode", resumable=True, terminal_resume=None)
        self.external("opencode-legacy", kind="opencode", fixture="opencode.jsonl",
                      parser="opencode", resumable=True)
        self.external("opencode-ancient", kind="opencode", fixture="opencode.jsonl")
        self.external("custom-bad-tpl", kind="badcli", fixture="opencode.jsonl",
                      parser="opencode", resumable=True, terminal_resume=[""])
        self.external("custom-noid-tpl", kind="noidcli", fixture="opencode.jsonl",
                      parser="opencode", resumable=True, terminal_resume=["noidcli", "-c"])

        listing = self.data("ls")
        sessions = {s["session_id"]: s for s in listing["sessions"]}
        self.assertEqual(sessions["claude-main"]["terminal_resume_cmd"],
                         "cd %s && claude --resume claude-main" % qwork)
        self.assertEqual(sessions["codex-main"]["terminal_resume_cmd"],
                         "cd %s && codex resume --no-daemon codex-main" % qwork)
        self.assertEqual(sessions["agy-nocwd"]["terminal_resume_cmd"], "agy --resume agy-nocwd")
        self.assertEqual(sessions["-dash-codex"]["terminal_resume_cmd"],
                         "cd %s && codex resume --no-daemon -- -dash-codex" % qwork)
        self.assertEqual(sessions["-dash-claude"]["terminal_resume_cmd"], "claude --resume=-dash-claude")

        runs = {r["id"]: r for r in listing["runs"]}
        self.assertEqual(runs["claude-ext"]["terminal_resume_cmd"],
                         "cd %s && claude --resume claude-session-sample" % qwork)
        self.assertEqual(self.data("show", "claude-ext")["terminal_resume_cmd"],
                         runs["claude-ext"]["terminal_resume_cmd"])
        self.assertIsNone(runs["codex-pending"]["resume_cmd"])
        self.assertIsNone(runs["codex-pending"]["terminal_resume_cmd"])
        self.assertEqual(runs["codex-old"]["terminal_resume_cmd"],
                         "cd %s && codex resume --no-daemon thread-old" % qwork)
        self.assertEqual(runs["codex-new"]["terminal_resume_cmd"],
                         "cd %s && codex resume --no-daemon thread-new" % qwork)
        self.assertIsNone(runs["custom-tpl"]["resume_cmd"])
        self.assertEqual(runs["custom-tpl"]["terminal_resume_cmd"],
                         "cd %s && mycli attach --id=ses_sample" % qwork)
        self.assertIsNotNone(runs["opencode-explicit-null"]["resume_cmd"])
        self.assertIsNone(runs["opencode-explicit-null"]["terminal_resume_cmd"])
        self.assertIsNone(runs["opencode-legacy"]["terminal_resume_cmd"])
        self.assertIsNotNone(runs["opencode-legacy"]["resume_cmd"])
        self.assertIsNone(runs["opencode-ancient"]["terminal_resume_cmd"])
        self.assertIsNone(runs["custom-bad-tpl"]["terminal_resume_cmd"])
        self.assertIsNone(runs["custom-noid-tpl"]["terminal_resume_cmd"])
