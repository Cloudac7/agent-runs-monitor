import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

from support import FIXTURES, LSTART, RunCase


class WrapperTests(RunCase):
    def start(self, kind, out, env):
        gate = self.base / (kind + "-gate")
        gate.unlink(missing_ok=True)
        env = dict(self.env, STUB_GATE=str(gate), **env)
        proc = subprocess.Popen([kind + "-run", "-o", str(out), "--no-preamble", "Sample task."],
                                cwd=self.work, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

        def cleanup():
            gate.touch()
            proc.communicate(timeout=5)

        self.addCleanup(cleanup)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for path in (self.registry / "runs").glob("*-%s.json" % proc.pid):
                record = json.loads(path.read_bytes())
                events = out / "events.jsonl"
                if record["child_pid"] and events.exists() and events.stat().st_size:
                    return proc, gate, path, record
            if proc.poll() is not None:
                self.fail("wrapper exited during startup: %r" % (proc.communicate(),))
            time.sleep(0.01)
        self.fail("no running snapshot with a child PID")

    def outputs(self, kind, out, session, rc=0, final=True, status=None):
        if kind == "codex":
            startup = "model=gpt-6.2-astra effort=max sandbox=workspace-write"
            suffix = ""
        elif kind == "agy":
            startup = "model=gemini-4-neon-xhigh mode=auto"
            suffix = "   status: " + (status or "SUCCESS")
        else:
            startup = "model=default effort=high mode=auto"
            suffix = "   status: " + (status or "success")
        stderr = "%s-run: %s workdir=%s run_dir=%s\n" % (kind, startup, self.work, out)
        stdout = ("== %s-run finished ==\nexit:    %s%s\nrun_dir: %s\n" % (kind, rc, suffix, out)
                  + 'session: %s   (续接: %s-run -C %s -r %s "...")\n' %
                  (session, kind, self.work, session))
        if final:
            stdout += "--- final.md ---\nSample result.\n"
        else:
            stdout += "--- 无最终答复；stderr.log 末尾 ---\nSample diagnostic.\n"
        return stdout, stderr

    def test_running_snapshot_then_done_and_original_outputs(self):
        for kind, session in (("codex", "thread-sample"), ("agy", "conversation-sample"),
                              ("claude", "claude-session-sample")):
            with self.subTest(kind=kind):
                out = self.base / kind / "run"
                proc, gate, path, run = self.start(kind, out, dict(
                    CLAUDE_CODE_SESSION_ID="sample-session", CLAUDE_PID=str(os.getpid()),
                    HC_TERMINAL_ID="t2"))
                fields = ("schema run_id kind mode title state model effort sandbox workdir run_dir "
                          "review_target resume_of wrapper_pid wrapper_lstart pgid child_pid started_at "
                          "ended_at exit_code signal external_session claude_session claude_pid "
                          "parent_host parent_session hc_terminal")
                self.assertEqual(set(run), set(fields.split()))
                self.assertEqual(run["schema"], 1)
                self.assertRegex(path.stem, r"^%s-\d{8}-\d{6}-%d$" % (kind, proc.pid))
                self.assertEqual(path.stem, run["run_id"])
                self.assertEqual((run["kind"], run["state"], run["title"]), (kind, "running", "Sample task."))
                self.assertEqual((run["wrapper_pid"], run["wrapper_lstart"], run["pgid"]),
                                 (proc.pid, LSTART, os.getpgid(proc.pid)))
                self.assertNotEqual(run["child_pid"], proc.pid)
                os.kill(run["child_pid"], 0)
                self.assertEqual((run["claude_session"], run["claude_pid"], run["parent_host"],
                                  run["parent_session"], run["hc_terminal"]),
                                 ("sample-session", os.getpid(), "claude", "sample-session", "t2"))
                self.assertEqual((run["workdir"], run["run_dir"]), (str(self.work), str(out)))
                self.assertEqual((run["ended_at"], run["exit_code"], run["signal"],
                                  run["external_session"]), (None,) * 4)
                self.assertIsInstance(run["started_at"], int)
                if kind == "claude":
                    self.assertIsNone(run["model"])
                    self.assertEqual(run["effort"], "high")
                listing = self.data("ls", "--terminal", "t2")["runs"]
                live = next(row for row in listing if row["id"] == run["run_id"])
                self.assertEqual((live["state"], live["source"]), ("running", "external"))
                self.assertIn(session, live["resume_cmd"])
                gate.touch()
                self.assertEqual(proc.communicate(timeout=5), self.outputs(kind, out, session))
                self.assertEqual(proc.returncode, 0)
                ended = json.loads(path.read_bytes())
                self.assertEqual(ended["started_at"], run["started_at"])
                self.assertGreaterEqual(ended["ended_at"], run["started_at"])
                self.assertEqual(ended["child_pid"], run["child_pid"])
                self.assertEqual((ended["state"], ended["exit_code"], ended["external_session"]),
                                 ("done", 0, session))
                events = (out / "events.jsonl").read_bytes()
                ends = [int(line.split()[0]) for line in (out / "events.times").read_text().splitlines()]
                self.assertEqual(ends, [i + 1 for i, c in enumerate(events) if c == ord("\n")])
                expected_status = {"codex": None, "agy": "SUCCESS", "claude": "success"}[kind]
                self.assertEqual((ended["final_bytes"], ended["result_status"]),
                                 (len((out / "final.md").read_bytes()), expected_status))
                self.assertEqual((out / "session.txt").read_bytes(), (session + "\n").encode())
                self.assertEqual((out / "prompt.md").read_bytes(), b"Sample task.\n")
                self.assertEqual((out / "events.jsonl").read_bytes(), (FIXTURES / (kind + ".jsonl")).read_bytes())
                self.assertEqual((out / "stderr.log").read_bytes(), b"Sample diagnostic.\n")
                self.assertEqual((out / "final.md").read_bytes(),
                                 b"Sample result." if kind == "codex" else b"Sample result.\n")

    def test_failed_exit_and_original_no_final_output(self):
        agy_events = self.base / "failure.jsonl"
        agy_events.write_text('{"event":"result","result":{"conversation_id":"example","status":"ERROR"}}\n')
        claude_events = self.base / "claude-failure.jsonl"
        claude_events.write_text('{"type":"result","subtype":"error_during_execution","is_error":true,"session_id":"claude-err"}\n')
        for kind, session, events, status in (
                ("codex", "thread-example", FIXTURES / "codex-failed.jsonl", None),
                ("agy", "example", agy_events, "ERROR"),
                ("claude", "claude-err", claude_events, "error_during_execution")):
            with self.subTest(kind=kind):
                out = self.base / kind
                result = self.invoke([kind + "-run", "-o", out, "Sample."],
                                     env=dict(STUB_EXIT="7", STUB_NO_FINAL="1", STUB_EVENTS=str(events)))
                self.assertEqual(result.returncode, 7)
                self.assertEqual((result.stdout, result.stderr),
                                 self.outputs(kind, out, session, rc=7, final=False, status=status))
                path, = (self.registry / "runs").glob(kind + "-*.json")
                run = json.loads(path.read_bytes())
                self.assertEqual((run["state"], run["exit_code"], run["external_session"], run["result_status"]),
                                 ("failed", 7, session, status))
                self.assertEqual((run["claude_session"], run["claude_pid"], run["parent_host"],
                                  run["parent_session"], run["hc_terminal"]), (None,) * 5)

    def test_parent_host_detection_for_agy_and_codex_hosts(self):
        cases = [
            ("codex", dict(ANTIGRAVITY_CONVERSATION_ID="agy-conv-1", HC_TERMINAL_ID="t4"),
             "agy", "agy-conv-1", None, "t4"),
            ("claude", dict(ANTIGRAVITY_CONVERSATION_ID="agy-conv-2", HC_TERMINAL_ID="t4"),
             "agy", "agy-conv-2", None, "t4"),
            ("agy", dict(CODEX_THREAD_ID="codex-thread-1", HC_TERMINAL_ID="t5"),
             "codex", "codex-thread-1", None, "t5"),
            ("claude", dict(CODEX_THREAD_ID="codex-thread-2"),
             "codex", "codex-thread-2", None, None),
        ]
        for kind, extra_env, p_host, p_sid, c_sid, term in cases:
            with self.subTest(kind=kind, host=p_host):
                existing = set((self.registry / "runs").glob("*.json"))
                result = self.invoke([kind + "-run", "--no-preamble", "Sample."], env=extra_env)
                self.assertEqual(result.returncode, 0, result.stderr)
                path, = set((self.registry / "runs").glob("*.json")) - existing
                run = json.loads(path.read_bytes())
                self.assertEqual((run["parent_host"], run["parent_session"], run["claude_session"],
                                  run["hc_terminal"]), (p_host, p_sid, c_sid, term))

    def test_forward_signals_wait_for_child_and_register_killed(self):
        for kind in ("codex", "agy", "claude"):
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                with self.subTest(kind=kind, signal=sig):
                    log = self.base / (kind + sig.name)
                    out = self.base / kind / sig.name
                    proc, gate, path, running = self.start(kind, out, dict(STUB_SIGNAL_LOG=str(log)))
                    # Same process group as the wrapper: a group kill reaches the agent too.
                    self.assertEqual(os.getpgid(running["child_pid"]), running["pgid"])
                    proc.send_signal(sig)
                    stdout, stderr = proc.communicate(timeout=4)
                    self.assertEqual(proc.returncode, 128 + sig)
                    self.assertEqual(stdout, "")
                    self.assertEqual(len(stderr.splitlines()), 1, stderr)
                    # Background children ignore SIGINT, so INT reaches them as TERM.
                    self.assertEqual(log.read_text(), "SIGTERM" if sig == signal.SIGINT else sig.name)
                    with self.assertRaises(ProcessLookupError):
                        os.kill(running["child_pid"], 0)
                    record = json.loads(path.read_bytes())
                    self.assertEqual((record["state"], record["signal"], record["exit_code"]),
                                     ("killed", sig.name[3:], 128 + sig))
                    self.assertGreaterEqual(record["ended_at"], running["started_at"])

    def test_titles_modes_defaults_and_symlink_install(self):
        prompt = self.base / "input.md"
        prompt.write_text("Another line\n## File heading\n")
        cases = [
            ("codex", ["-T", "例" * 68, "--review", "main"], "例" * 60, "review"),
            ("codex", ["--review", "uncommitted", "# ignored"], "审查 uncommitted", "review"),
            ("codex", ["-f", str(prompt), "-r", "last", "Intro"], "File heading", "resume"),
            ("agy", ["-T", "Manual", "-r", "example", "--mode", "accept-edits", "Intro"],
             "Manual", "accept-edits"),
            ("agy", ["--mode", "plan", "-f", "-", "Intro"], "Input heading", "plan"),
            ("agy", ["\n   First line  \nNext line"], "First line", "auto"),
            ("codex", ["  "], "", "exec"),
            ("claude", ["-T", "Manual Claude", "-m", "opus", "-e", "max", "--mode", "plan", "Intro"],
             "Manual Claude", "plan"),
            ("claude", ["-r", "last", "-f", "-", "Intro"], "Input heading", "auto"),
        ]
        for kind, args, title, mode in cases:
            with self.subTest(args=args):
                existing = set((self.registry / "runs").glob("*.json"))
                result = self.invoke([kind + "-run", *args], stdin="### Input heading\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                path, = set((self.registry / "runs").glob("*.json")) - existing
                run = json.loads(path.read_bytes())
                self.assertEqual((run["title"], run["mode"]), (title, mode))
                self.assertEqual(Path(run["run_dir"]).parent, self.artifacts)
                self.assertEqual(run["review_target"], args[args.index("--review")+1] if "--review" in args else None)
                self.assertEqual(run["resume_of"], args[args.index("-r")+1] if "-r" in args else None)
                if kind in ("agy", "claude"):
                    self.assertIsNone(run["sandbox"])
                if mode == "review":
                    self.assertEqual((run["sandbox"], run["effort"], run["model"]),
                                     ("read-only", "high", "gpt-6.2-sol"))

    def test_dry_run_and_help(self):
        for kind in ("codex", "agy", "claude"):
            help_text = self.invoke([kind + "-run", "-h"])
            self.assertIn("-T TITLE", help_text.stdout)
            self.assertEqual(self.invoke([kind + "-run", "-T"]).returncode, 2)
            out = self.artifacts / kind
            args = [kind + "-run", "--dry-run", "-o", str(out), "--no-preamble", "Sample."]
            without_title = self.invoke(args)
            with_title = self.invoke(args + ["-T", "Private title"])
            self.assertEqual(with_title.returncode, 0)
            self.assertEqual(with_title.stderr, "")
            self.assertEqual(with_title.stdout, without_title.stdout)
            self.assertIn(str(out / "prompt.md"), with_title.stdout)
            self.assertEqual(list(out.iterdir()), [out / "prompt.md"])
            self.assertFalse(self.registry.exists())

    def test_registry_unwritable_warns_once_and_preserves_exit_and_output(self):
        denied = self.base / "no-write"
        denied.mkdir(mode=0o500)
        self.addCleanup(denied.chmod, 0o700)
        if os.access(denied, os.W_OK):
            # Root can write a 0500 directory; a regular file also denies mkdir.
            denied = self.base / "regular-file"
            denied.touch()
        for kind, code in (("codex", "9"), ("agy", "0"), ("claude", "0")):
            out = self.base / kind
            args = [kind + "-run", "-o", out, "Sample."]
            original = self.invoke(args, env={"STUB_EXIT": code})
            result = self.invoke(args, env=dict(STUB_EXIT=code, AGENT_RUNS_REGISTRY=str(denied)))
            self.assertEqual(result.returncode, int(code))
            self.assertEqual(result.stdout, original.stdout)
            self.assertTrue(result.stderr.startswith(original.stderr))
            extra = result.stderr[len(original.stderr):].splitlines()
            self.assertEqual(len(extra), 1, result.stderr)
            self.assertTrue(extra[0].startswith("agent-runs: registry "))

    def test_jq_registry_error_cleans_temporary_file(self):
        jq = self.tools / "jq"
        jq.write_text('#!/bin/sh\nif [ "$1" = "-Rs" ]; then echo "jq error" >&2; exit 4; fi\n'
                      'exec "$TEST_REAL_JQ" "$@"\n')
        jq.chmod(0o755)
        result = self.invoke(["codex-run", "Sample."], env={"TEST_REAL_JQ": shutil.which("jq")})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(result.stderr.splitlines()), 2, result.stderr)
        self.assertIn("agent-runs: registry ", result.stderr)
        self.assertNotIn("jq error", result.stderr)
        self.assertEqual(list((self.registry / "runs").iterdir()), [])

    def test_terminal_snapshot_recovers_failed_child_pid_update(self):
        jq = self.tools / "jq"
        jq.write_text('#!/bin/sh\nif [ "$1" = "--argjson" ] && [ "$2" = child ]; then exit 4; fi\n'
                      'exec "$TEST_REAL_JQ" "$@"\n')
        jq.chmod(0o755)
        result = self.invoke(["codex-run", "Sample."], env={"TEST_REAL_JQ": shutil.which("jq")})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr.count("agent-runs: registry "), 1)
        path, = (self.registry / "runs").iterdir()
        record = json.loads(path.read_bytes())
        self.assertEqual((record["state"], record["exit_code"]), ("done", 0))
        self.assertIsInstance(record["child_pid"], int)
