import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import time

from support import FIXTURES, LSTART, ROOT, RunCase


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


class AgentRunTests(RunCase):
    def agent_run(self, *args, env=None):
        return self.invoke(["agent-run", *args], env=env)

    def runners(self, declarations):
        path = self.base / "runners.json"
        path.write_text(json.dumps(declarations))
        return dict(AGENT_RUNS_RUNNERS=str(path))

    def record(self, prefix):
        record, = [json.loads(p.read_bytes()) for p in (self.registry / "runs").glob(prefix + "-*.json")]
        return record

    def test_opencode_run_is_recorded_parsed_and_reported_like_the_others(self):
        out, argv, stdin = self.base / "oc", self.base / "argv.json", self.base / "stdin.txt"
        result = self.agent_run("opencode", "-o", str(out), "--no-preamble", "Sample task.",
                                env=dict(STUB_ARGV=str(argv), STUB_STDIN=str(stdin)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(argv.read_text()), ["run", "--format", "json", "--standalone"])
        self.assertEqual(stdin.read_text(), "Sample task.\n")
        self.assertEqual(result.stderr, "agent-run: runner=opencode model=default mode=default workdir=%s run_dir=%s\n"
                         % (self.work, out))
        self.assertEqual(result.stdout,
                         "== agent-run opencode finished ==\nexit:    0   status: stop\nrun_dir: %s\n"
                         'session: ses_sample   (续接: agent-run opencode -C %s -r ses_sample "...")\n'
                         "--- final.md ---\nSample result.\n" % (out, str(self.work).replace(" ", "\\ ")))
        record = self.record("opencode")
        self.assertEqual({k: record[k] for k in ("kind", "mode", "title", "state", "exit_code", "external_session",
                                                  "result_status", "parser", "resumable", "final_bytes")},
                         dict(kind="opencode", mode="default", title="Sample task.", state="done", exit_code=0,
                              external_session="ses_sample", result_status="stop", parser="opencode",
                              resumable=True, final_bytes=len("Sample result.")))
        self.assertEqual((out / "final.md").read_text(), "Sample result.")
        self.assertEqual((out / "session.txt").read_text(), "ses_sample\n")
        shown = self.data("show", record["run_id"])
        self.assertEqual((shown["state"], shown["kind"]), ("done", "opencode"))
        self.assertEqual(shown["resume_cmd"], "agent-run opencode -C %s -r ses_sample \"...\"" % shlex.quote(str(self.work)))
        self.assertEqual([(s["kind"], s["text"], s["status"], s["duration_s"], s["detail"]) for s in shown["timeline"]],
                         [("reasoning", "Read the file first.", "ok", 0.3, None),
                          ("tool", "read /tmp/sample.txt", "ok", 0.4, None),
                          ("command", "make test", "error", 0.9, "退出码 1"),
                          ("message", "Sample result.", "ok", 0.8, None)])
        self.assertEqual(shown["tokens"], dict(input=1050, output=44, cached=1000, reasoning=6))

    def test_options_map_to_what_the_runner_declares(self):
        argv, stdin = self.base / "argv.json", self.base / "stdin.txt"
        for options, added in ((["-m", "provider/model"], ["-m", "provider/model"]),
                               # The effort joins the model name: provider/model#variant.
                               (["-m", "provider/model", "-e", "high"], ["-m", "provider/model#high"]),
                               (["-m", "provider/model#max"], ["-m", "provider/model#max"]),
                               (["--mode", "auto"], ["--auto"]),
                               (["--mode", "plan"], ["--agent", "plan"]),
                               (["-r", "ses_1"], ["-s", "ses_1"]),
                               (["-r", "last"], ["-c"]),
                               (["-a", "--thinking", "-a", "--variant=high"], ["--thinking", "--variant=high"]),
                # The prompt can start with a dash: on stdin it is never read as an option.
                (["--", "--help"], [])):
            with self.subTest(options=options):
                prompt = [] if "--" in options else ["Task"]
                result = self.agent_run("opencode", "--no-preamble", *options, *prompt,
                                        env=dict(STUB_ARGV=str(argv), STUB_STDIN=str(stdin)))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(argv.read_text()), ["run", "--format", "json", "--standalone", *added])
                self.assertEqual(stdin.read_text(), ("--help" if not prompt else "Task") + "\n")
        dry = self.agent_run("opencode", "--dry-run", "-o", str(self.base / "dry"), "-m", "provider/model", "Task")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(dry.stdout, "cd %s &&\nopencode run --format json --standalone -m provider/model < %s\n"
                         % (str(self.work).replace(" ", "\\ "), (self.base / "dry/prompt.md")))
        self.assertIn("[Run mode]", (self.base / "dry/prompt.md").read_text())

    def test_model_and_effort_recorded_then_replaced_by_what_opencode_used(self):
        for n, (options, model, effort) in enumerate(((["-m", "provider/model#max"], "provider/model", "max"),
                                       (["-m", "provider/model", "-e", "high"], "provider/model", "high"),
                                       (["-m", "provider/model"], "provider/model", None),
                                       ([], None, None))):
            with self.subTest(options=options):
                out = self.base / ("run-%d" % n)
                result = self.agent_run("opencode", "-o", str(out), *options, "--no-preamble", "t")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("model=%s%s mode=" % (model or "default", " effort=" + effort if effort else ""),
                              result.stderr)
                record, = [r for r in map(json.loads, map(Path.read_bytes, (self.registry / "runs").glob("*.json")))
                           if r["run_dir"] == str(out)]
                self.assertEqual((record["model"], record["effort"], record.get("model_actual")), (model, effort, None))
        # opencode's own database says what it used: the wrapper records that when the run ends,
        # with the database opencode named (a runner's env can move it). A reply from before the
        # run started is not its own (the same session resumed).
        later = self.now + 60000  # replies the runs below make
        default_db = self.opencode_replies(("ses_sample", self.now - 60000, dict(id="earlier-model")),
                                           ("ses_sample", later, dict(id="sample-model", providerID="sample")))
        isolated = self.base / "isolated-data"
        self.opencode_replies(("ses_sample", later, dict(id="isolated-model", providerID="sample", variant="low")),
                              path=isolated / "opencode/opencode.db")
        builtin = json.loads((ROOT / "scripts/runners.json").read_text())["opencode"]
        unprobed = {k: v for k, v in builtin.items() if k != "session_db_command"}
        probes = self.base / "probes.log"
        env = self.runners({"isolated": dict(builtin, env={"XDG_DATA_HOME": str(isolated)}), "unprobed": unprobed})
        for runner, db, used, probed in (
                ("opencode", default_db, ("sample/sample-model", "default"), True),
                ("isolated", isolated / "opencode/opencode.db", ("sample/isolated-model", "low"), True),
                # Only a runner that declares how is asked where its database is: the command
                # could be anything that takes opencode's options, and would take the probe as a task.
                ("unprobed", None, ("sample/sample-model", "default"), False)):
            with self.subTest(runner=runner):
                if probes.exists():
                    probes.unlink()
                out = self.base / ("used-" + runner)
                result = self.agent_run(runner, "-o", str(out), "-m", "provider/model#max", "--no-preamble", "t",
                                        env=dict(env, STUB_PROBE_LOG=str(probes)))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(probes.exists(), probed)
                record, = [r for r in map(json.loads, map(Path.read_bytes, (self.registry / "runs").glob("*.json")))
                           if r["run_dir"] == str(out)]
                self.assertEqual((record["model"], record["effort"], record["model_actual"], record.get("session_db")),
                                 used + (True, str(db) if db else None))
                listed = {r["id"]: r for r in self.data("ls")["runs"]}
                self.assertEqual((listed[record["run_id"]]["model"], listed[record["run_id"]]["effort"]), used)
        # Only replies from before the run: it keeps what -m said.
        default_db.unlink()
        self.opencode_replies(("ses_sample", self.now - 60000, dict(id="earlier-model")))
        out = self.base / "no-reply"
        result = self.agent_run("opencode", "-o", str(out), "-m", "provider/model#max", "--no-preamble", "t")
        self.assertEqual(result.returncode, 0, result.stderr)
        record, = [r for r in map(json.loads, map(Path.read_bytes, (self.registry / "runs").glob("*.json")))
                   if r["run_dir"] == str(out)]
        self.assertEqual((record["model"], record["effort"], record.get("model_actual")), ("provider/model", "max", None))

    def test_declaration_and_option_errors_register_nothing(self):
        env = self.runners({"bad": {"command": "x"}, "codex": {"command": ["codex"]},
                            "gone": {"command": ["no-such-tool"]}, "odd": {"command": ["opencode"], "modes": {"a": "x"}},
                            "nullmode": {"command": ["opencode"], "modes": {"plan": None}},
                            "fmt": {"command": ["opencode"], "parser": "xml"},
                            "env": {"command": ["opencode"], "env": {"A": 1}},
                            "sep": {"command": ["opencode"], "model": ["-m", "{}"], "effort_in_model": 1},
                            "both": {"command": ["opencode"], "model": ["-m", "{}"], "effort": ["-e", "{}"],
                                     "effort_in_model": "#"},
                            "probe": {"command": ["opencode"], "session_db_command": []},
                            "term_empty": {"command": ["opencode"], "terminal_resume": []},
                            "term_blank": {"command": ["opencode"], "terminal_resume": [""]},
                            "term_str": {"command": ["opencode"], "terminal_resume": "opencode -s {}"},
                            "term_noid": {"command": ["opencode"], "terminal_resume": ["opencode", "-c"]}})
        for argv, code, message in (
                (["nosuch", "t"], 2, "没有名为 nosuch 的 runner"),
                (["opencode", "-e", "high", "t"], 2, "-e 须与 -m 一起给"),
                (["opencode", "-m", "p/m#max", "-e", "high", "t"], 2, "-m p/m#max 已带强度，不要再给 -e"),
                (["opencode", "-m", "p/m", "-e", "#high", "t"], 2, "-e 只写强度本身（如 high），不带 #"),
                (["sep", "t"], 2, "effort_in_model 须是非空字符串"),
                (["both", "t"], 2, "不能再声明 effort"),
                (["probe", "t"], 2, "session_db_command 须是非空字符串数组"),
                (["term_empty", "t"], 2, "terminal_resume 须是非空字符串数组"),
                (["term_blank", "t"], 2, "terminal_resume 须是非空字符串数组"),
                (["term_str", "t"], 2, "terminal_resume 须是非空字符串数组"),
                (["term_noid", "t"], 2, "terminal_resume 须在某一项里用 {} 代表会话 id"),
                (["opencode", "--mode", "yolo", "t"], 2, "--mode 只接受 auto|default|plan"),
                (["bad", "t"], 2, "缺少 command"),
                (["codex", "t"], 2, "请用专用包装脚本 codex-run"),
                (["odd", "t"], 2, "都须是字符串数组"),
                (["nullmode", "--mode", "plan", "t"], 2, "都须是字符串数组"),
                (["opencode", "t", "-m"], 2, "-m 缺少取值"),
                (["opencode", "t", "-C"], 2, "-C 缺少取值"),
                (["fmt", "t"], 2, "parser 只能是"),
                (["env", "t"], 2, "env 须是"),
                (["gone", "t"], 127, "找不到 no-such-tool 命令"),
                (["opencode"], 2, "缺少任务提示"),
                ([], 2, "第一个参数须是 runner 名")):
            with self.subTest(argv=argv):
                result = self.agent_run(*argv, env=env)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(message, result.stderr)
        self.assertFalse((self.registry / "runs").exists())
        self.assertFalse(self.artifacts.exists())
        # --list copes with a malformed entry.
        listed = self.agent_run("--list", env=env)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("bad\t未安装\t", listed.stdout.splitlines())
        broken = self.runners(["not", "an", "object"])
        self.assertEqual(self.agent_run("--list", env=broken).returncode, 2)
        # An entry that is not an object at all affects only itself.
        listed = self.agent_run("--list", env=self.runners({"toolx": False}))
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(listed.stdout.splitlines(), ["opencode\t已安装\tOpenCode（opencode run）", "toolx\t未安装\t"])

    def test_unreadable_prompt_file_starts_nothing(self):
        brief = self.base / "brief.md"
        brief.write_text("Only touch docs/.\n")
        brief.chmod(0)
        self.addCleanup(brief.chmod, 0o644)
        for wrapper in ("agent-run", "codex-run", "agy-run", "claude-run"):
            with self.subTest(wrapper=wrapper):
                args = ["opencode"] if wrapper == "agent-run" else []
                argv = self.base / "argv.json"
                result = self.invoke([wrapper, *args, "Task", "-f", str(brief)], env=dict(STUB_ARGV=str(argv)))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("%s: 读不了提示文件 %s" % (wrapper, brief), result.stderr)
                self.assertFalse(argv.exists())
        self.assertFalse((self.registry / "runs").exists())

    def test_command_found_where_and_how_it_runs(self):
        # Through PATH from the declared env, and relative to -C.
        private = self.base / "private-bin"
        private.mkdir()
        (private / "toolp").symlink_to(FIXTURES / "fake-agent")
        (self.work / "toolw").symlink_to(FIXTURES / "fake-agent")
        output = self.base / "out.txt"
        output.write_text("Done.\n")
        env = self.runners({"p": {"command": ["toolp"], "parser": "text",
                                  "env": {"PATH": "%s:%s" % (private, self.env["PATH"])}},
                            "w": {"command": ["./toolw"], "parser": "text"}})
        for runner in ("p", "w"):
            with self.subTest(runner=runner):
                result = self.agent_run(runner, "-C", str(self.work), "--no-preamble", "t",
                                        env=dict(env, STUB_EVENTS=str(output)))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout.endswith("--- final.md ---\nDone.\n"), result.stdout)
        # --list looks with the same env: a PATH of the declaration's own counts, one that leaves
        # the tool out does too.
        env = self.runners({"p": {"command": ["toolp"], "env": {"PATH": "%s:/usr/bin:/bin" % private}},
                            "hidden": {"command": ["opencode"], "env": {"PATH": "/usr/bin:/bin"}}})
        listed = self.agent_run("--list", env=env).stdout.splitlines()
        self.assertIn("p\t已安装\t", listed)
        self.assertIn("hidden\t未安装\t", listed)

    def test_wrappers_refuse_an_option_without_its_value(self):
        for wrapper in ("codex-run", "agy-run", "claude-run"):
            for option in ("-m", "-C", "-T"):
                with self.subTest(wrapper=wrapper, option=option):
                    result = self.invoke([wrapper, "Task", option])
                    self.assertEqual((result.returncode, result.stderr), (2, "%s: %s 缺少取值\n" % (wrapper, option)))

    def test_agy_plan_runs_commands_in_a_read_only_sandbox(self):
        # Headless, agy denies whatever needs an approval and ends the turn without an answer;
        # plan mode would deny every shell command. Its commands go to the terminal sandbox,
        # for this run only.
        argv = self.base / "argv.json"
        settings = ["--settings", '{"toolPermission":"proceed-in-sandbox"}']
        for args, sandbox, note in ((["--mode", "plan"], True, True),
                                    (["--mode", "plan", "--yolo"], False, False),
                                    (["--mode", "plan", "--no-preamble"], True, False),
                                    ([], False, False),
                                    (["--sandbox"], False, False)):
            with self.subTest(args=args):
                out = self.base / ("a-" + "-".join(args))
                result = self.invoke(["agy-run", "-o", str(out), *args, "Task."], env=dict(STUB_ARGV=str(argv)))
                self.assertEqual(result.returncode, 0, result.stderr)
                seen = json.loads(argv.read_text())
                self.assertEqual(seen[seen.index("--settings"):seen.index("--settings") + 2] if "--settings" in seen else [],
                                 settings if sandbox else [])
                self.assertEqual("--sandbox" in seen, sandbox or "--sandbox" in args)
                self.assertEqual("[Plan mode]" in (out / "prompt.md").read_text(), note)
        dry = self.invoke(["agy-run", "--dry-run", "-o", str(self.base / "dry"), "--mode", "plan", "Task."])
        self.assertIn("--sandbox --settings \\{\\\"toolPermission\\\":\\\"proceed-in-sandbox\\\"\\}", dry.stdout)

    def test_agy_run_without_an_answer(self):
        # agy answers "" and exits 0 after a denied approval: the run failed, and says how to go on.
        events = self.base / "empty.jsonl"
        events.write_text('{"event":"result","result":{"conversation_id":"conv-empty","status":"SUCCESS","response":""}}\n')
        denied = ('jetski: no output produced — a tool required the "command" permission that headless mode '
                  'cannot prompt for, so it was auto-denied.')
        for stderr, code in ((denied, 4), ("Other diagnostic.", 0)):
            with self.subTest(stderr=stderr):
                out = self.base / ("e%d" % code)
                result = self.invoke(["agy-run", "-o", str(out), "--mode", "plan", "Task."],
                                     env=dict(STUB_EVENTS=str(events), STUB_STDERR=stderr))
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual((out / "final.md").read_bytes(), b"")
                self.assertIn("--- 无最终答复；stderr.log 末尾 ---\n%s\n" % stderr, result.stdout)
                self.assertEqual("-r conv-empty 续接" in result.stdout, code == 4)
                path, = (self.registry / "runs").glob("agy-*.json")
                run = json.loads(path.read_bytes())
                self.assertEqual((run["state"], run["exit_code"], run["final_bytes"]),
                                 ("failed" if code else "done", code, 0))
                listed, = self.data("ls", "--all")["runs"]
                self.assertEqual(listed["state"], "failed")
                path.unlink()

    def test_codex_bypasses_the_proxy_it_inherits(self):
        # Claude Code passes its HTTP(S)_PROXY (the user's relay) to what it starts; Codex's
        # Responses WebSocket cannot get through it. Codex's own shell commands get their
        # proxy from ~/.codex/config.toml, not from this environment.
        seen = self.base / "proxy.json"
        proxy = "http://127.0.0.1:9"
        for wrapper, no_proxy, expected in (("codex-run", "", "*"), ("codex-run", None, "*"),
                                            ("codex-run", "localhost", "localhost"), ("agy-run", "", "")):
            with self.subTest(wrapper=wrapper, no_proxy=no_proxy):
                env = dict(self.env, HTTPS_PROXY=proxy, STUB_PROXY=str(seen))
                for name in ("NO_PROXY", "no_proxy"):
                    env.pop(name, None)
                    if no_proxy is not None:
                        env[name] = no_proxy
                result = self.invoke([wrapper, "-o", str(self.base / ("p-%s-%s" % (wrapper, no_proxy))),
                                      "--no-preamble", "Sample task."], env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(seen.read_text()),
                                 {"HTTPS_PROXY": proxy, "NO_PROXY": expected,
                                  "no_proxy": None if no_proxy is None and wrapper != "codex-run" else expected})

    def test_user_runner_with_prompt_on_stdin_plain_text_and_env(self):
        (self.tools / "toolx").symlink_to(FIXTURES / "fake-agent")
        output = self.base / "toolx.out"
        output.write_text("Working...\nAll done.\n")
        env = self.runners({"toolx": {"description": "Sample tool", "command": ["toolx", "--quiet"],
                                      "prompt": "stdin", "parser": "text", "env": {"RUNNER_SAMPLE": "on"}}})
        files = {name: self.base / (name + ".txt") for name in ("argv", "stdin", "env")}
        out = self.base / "tx"
        result = self.agent_run("toolx", "-o", str(out), "--no-preamble", "Sample task.",
                                env=dict(env, STUB_EVENTS=str(output), STUB_ARGV=str(files["argv"]),
                                         STUB_STDIN=str(files["stdin"]), STUB_ENV=str(files["env"])))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(files["argv"].read_text()), ["--quiet"])
        self.assertEqual((files["stdin"].read_text(), files["env"].read_text()), ("Sample task.\n", "on"))
        # The preview shows where the prompt comes from.
        dry = self.agent_run("toolx", "-o", str(self.base / "dry"), "--dry-run", "Sample task.", env=env)
        self.assertEqual(dry.stdout, "cd %s &&\nenv RUNNER_SAMPLE=on toolx --quiet < %s\n"
                         % (str(self.work).replace(" ", "\\ "), self.base / "dry/prompt.md"))
        self.assertEqual(result.stdout, "== agent-run toolx finished ==\nexit:    0\nrun_dir: %s\nsession: unknown\n"
                         "--- final.md ---\nWorking...\nAll done.\n" % out)
        record = self.record("toolx")
        self.assertEqual((record["parser"], record["resumable"], record["terminal_resume"],
                          record["external_session"], record["state"]),
                         ("text", False, None, None, "done"))
        shown = self.data("show", record["run_id"])
        self.assertEqual([(s["kind"], s["text"]) for s in shown["timeline"]],
                         [("message", "Working..."), ("message", "All done.")])
        self.assertIsNone(shown["resume_cmd"])
        self.assertIsNone(shown["terminal_resume_cmd"])
        listed = self.agent_run("--list", env=env).stdout.splitlines()
        self.assertIn("toolx\t已安装\tSample tool", listed)
        self.assertIn("opencode\t已安装\tOpenCode（opencode run）", listed)
        # The user's declaration replaces the built-in one of the same name.
        env = self.runners({"opencode": {"command": ["no-such-tool"], "description": "Mine"}})
        self.assertIn("opencode\t未安装\tMine", self.agent_run("--list", env=env).stdout.splitlines())

    def test_failed_run_and_stop(self):
        out = self.base / "fail"
        result = self.agent_run("opencode", "-o", str(out), "--no-preamble", "t",
                                env=dict(STUB_EVENTS=str(FIXTURES / "opencode-error.jsonl"), STUB_EXIT="1"))
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stdout.endswith("--- 无最终答复；错误 ---\nModel unavailable: sample/none\n"
                                               "--- stderr.log 末尾 ---\nSample diagnostic.\n"), result.stdout)
        record = self.record("opencode")
        self.assertEqual(record["failure"], "Model unavailable: sample/none")
        self.assertEqual(record["terminal_resume"], ["opencode", "-s", "{}"])
        failed = self.data("show", record["run_id"])
        self.assertEqual((failed["state"], failed["state_reason"], failed["external_session"]),
                         ("failed", "退出码 1", "ses_sample"))
        self.assertEqual(failed["terminal_resume_cmd"],
                         "cd %s && opencode -s ses_sample" % shlex.quote(str(self.work)))
        self.assertEqual([(s["kind"], s["text"]) for s in failed["timeline"]],
                         [("error", "Model unavailable: sample/none")])

        gate = self.base / "gate"
        proc = subprocess.Popen(["agent-run", "opencode", "-o", str(self.base / "held"), "--no-preamble", "t"],
                                cwd=self.work, env=dict(self.env, STUB_GATE=str(gate)),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (gate.touch(), proc.communicate(timeout=5)))
        deadline = time.monotonic() + 5
        while True:
            held = [json.loads(p.read_bytes()) for p in (self.registry / "runs").glob("opencode-*-%d.json" % proc.pid)]
            if held and held[0]["child_pid"]:
                break
            self.assertLess(time.monotonic(), deadline, "agent-run did not start")
            time.sleep(0.02)
        stopped = self.cli("stop", held[0]["run_id"], "--json")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(json.loads(stopped.stdout)["state"], "killed")
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 143)
