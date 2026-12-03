import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
FIXTURES = TESTS / "fixtures"
CLI = ROOT / "bin/agent-runs"
LSTART = "Wed Dec  2 12:34:56 2026"


class RunCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.work = self.base / "sample project"
        self.registry = self.base / "registry"
        self.artifacts = self.base / "artifacts"
        self.config = self.base / "claude"
        self.tools = self.base / "bin"
        for directory in (self.work, self.tools, self.base / "home"):
            directory.mkdir()
        for kind in ("codex", "agy", "claude"):
            (self.tools / kind).symlink_to(FIXTURES / "fake-agent")
            (self.tools / (kind + "-run")).symlink_to(ROOT / "scripts" / (kind + "-run"))
        (self.tools / "opencode").symlink_to(FIXTURES / "fake-agent")
        (self.tools / "agent-run").symlink_to(ROOT / "scripts/agent-run")
        (self.tools / "ps").symlink_to(FIXTURES / "ps")
        self.codex_home = self.base / "codex"
        self.agy_home = self.base / "agy"
        self.env = dict(PATH=str(self.tools) + os.pathsep + os.environ["PATH"],
                        HOME=str(self.base / "home"), TMPDIR=str(self.base),
                        AGENT_RUNS_REGISTRY=str(self.registry), AGENT_RUNS_DIR=str(self.artifacts),
                        CLAUDE_CONFIG_DIR=str(self.config),
                        CODEX_HOME=str(self.codex_home),
                        ANTIGRAVITY_APP_DATA_DIR=str(self.agy_home), LC_ALL="C")
        self.now = time.time_ns() // 1_000_000

    def invoke(self, argv, *, env=None, stdin=None):
        return subprocess.run(argv, input=stdin, text=True, capture_output=True, timeout=10,
                              cwd=self.work, env=dict(self.env, **(env or {})))

    def cli(self, *args, **options):
        return self.invoke([sys.executable, str(CLI), *args], **options)

    def data(self, *args):
        result = self.cli(*args, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def put(self, category, ident, record):
        directory = self.registry / category
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (ident + ".json")).write_text(json.dumps(record))
        return record

    def external(self, ident, kind="codex", fixture=None, **changes):
        directory = self.artifacts / ident
        directory.mkdir(parents=True)
        events = (FIXTURES / (fixture or (kind + ".jsonl"))).read_bytes()
        (directory / "events.jsonl").write_bytes(events)
        (directory / "final.md").write_text("Sample result.")
        record = dict(schema=1, run_id=ident, kind=kind, mode="exec" if kind == "codex" else "auto",
                      title="Sample run", state="done", model="sample-model", effort="high",
                      sandbox="workspace-write" if kind == "codex" else None, workdir=str(self.work),
                      run_dir=str(directory), review_target=None, resume_of=None,
                      wrapper_pid=os.getpid(), wrapper_lstart=LSTART, pgid=os.getpgrp(), child_pid=None,
                      started_at=self.now-2000, ended_at=self.now, exit_code=0, signal=None,
                      external_session=None, claude_session=None, claude_pid=None, hc_terminal=None)
        record.update(changes)
        return self.put("runs", ident, record)

    def opencode_replies(self, *replies, path=None):
        """opencode's own database as 2.2.5 lays it out (under the test HOME unless
        given): a row per reply, (session, time created in ms, model), in order, and a
        user message after them."""
        path = path or self.base / "home/.local/share/opencode/opencode.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path))
        con.execute("CREATE TABLE IF NOT EXISTS session_message (id text PRIMARY KEY, session_id text NOT NULL, "
                    "type text NOT NULL, seq integer NOT NULL, time_created integer NOT NULL, "
                    "time_updated integer NOT NULL, data text NOT NULL)")
        rows = [(session, at, "assistant", dict(model=model)) for session, at, model in replies]
        rows.append(("ses_sample", self.now, "user", dict(text="Task")))
        for session, at, kind, data in rows:
            seq = con.execute("SELECT count(*) FROM session_message").fetchone()[0] + 1
            con.execute("INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
                        ("msg_%d" % seq, session, kind, seq, at, at, json.dumps(data)))
        con.commit()
        con.close()
        return path

    def session(self, sid, terminal="t1", **changes):
        root = self.config / "projects/sample"
        record = dict(schema=1, session_id=sid, hc_terminal=terminal, started_at=self.now-4000,
                      updated_at=self.now, source="startup", cwd=str(self.work), claude_pid=os.getpid(),
                      claude_lstart=LSTART, transcript_path=str(root / (sid + ".jsonl")),
                      subagents_dir=str(root / sid / "subagents"))
        record.update(changes)
        return self.put("sessions", sid, record)

    def agent(self, sid, ident, *, finished=True, age=0, **changes):
        directory = self.config / "projects/sample" / sid / "subagents"
        directory.mkdir(parents=True, exist_ok=True)
        events = directory / ("agent-" + ident + ".jsonl")
        events.write_bytes((FIXTURES / "agent-sample.jsonl").read_bytes())
        meta = json.loads((FIXTURES / "agent-sample.meta.json").read_bytes())
        if not finished:
            del meta["finished"]
        meta.update(changes)
        metadata = events.with_suffix(".meta.json")
        metadata.write_text(json.dumps(meta))
        self.age(events, age)
        self.age(metadata, age)
        return events

    def age(self, path, seconds):
        stamp = self.now / 1000 - seconds
        os.utime(path, (stamp, stamp))
