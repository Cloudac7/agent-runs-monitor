import json
import os
from pathlib import Path
import subprocess
import sys
import time

from support import CLI, ROOT, RunCase


MCP_BIN = ROOT / "bin/agent-runs-mcp"


class McpTests(RunCase):
    def setUp(self):
        super().setUp()
        self.runners_file = self.base / "runners.json"
        self.custom_script = self.tools / "custom-agent"
        self.custom_script.write_text(
            "#!/usr/bin/env python3\n"
            "import json, signal, sys, time\n"
            "args = sys.argv[1:]\n"
            "if '--sleep' in args:\n"
            "    time.sleep(30)\n"
            "print('Step 1 from custom', flush=True)\n"
            "print('Final custom line', flush=True)\n",
            encoding="utf-8",
        )
        self.custom_script.chmod(0o755)
        self.runners_file.write_text(json.dumps({
            "custom-echo": {
                "command": ["custom-agent"],
                "description": "Custom echo agent",
                "mode_flag": ["--{mode}"],
                "model_flag": ["-m", "{model}"],
                "env": {"CUSTOM_FLAG": "1"},
            },
            "missing-tool": {
                "command": ["definitely-not-installed-binary-xyz"],
                "description": "Unavailable tool",
            },
        }), encoding="utf-8")
        self.mcp_env = dict(self.env, AGENT_RUNS_RUNNERS=str(self.runners_file))

    def spawn_mcp(self, extra_env=None):
        env = dict(self.mcp_env, **(extra_env or {}))
        proc = subprocess.Popen(
            [sys.executable, str(MCP_BIN)],
            cwd=self.work,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        def cleanup():
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            proc.stdin.close()
            proc.stdout.close()
            proc.stderr.close()
        self.addCleanup(cleanup)
        return proc

    @staticmethod
    def rpc_ndjson(proc, req):
        proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
        proc.stdin.flush()
        if "id" not in req or req.get("method", "").startswith("notifications/"):
            return None
        line = proc.stdout.readline()
        return json.loads(line.decode("utf-8"))

    @staticmethod
    def rpc_cl(proc, req):
        body = json.dumps(req).encode("utf-8")
        proc.stdin.write(("Content-Length: %d\r\n\r\n" % len(body)).encode("ascii") + body)
        proc.stdin.flush()
        if "id" not in req:
            return None
        length = None
        while True:
            hdr = proc.stdout.readline()
            if hdr.lower().startswith(b"content-length:"):
                length = int(hdr.split(b":", 1)[1].strip())
            if hdr in (b"", b"\r\n", b"\n"):
                break
        return json.loads(proc.stdout.read(length).decode("utf-8"))

    def call_tool(self, proc, req_id, name, arguments=None):
        resp = self.rpc_ndjson(proc, {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        })
        result = resp["result"]
        payload = json.loads(result["content"][0]["text"])
        return result["isError"], payload

    def test_protocol_handshake_framing_and_errors(self):
        # 1. NDJSON framing: initialize, initialized notification, ping, tools/list, JSON-RPC errors.
        proc = self.spawn_mcp()
        init = self.rpc_ndjson(proc, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test"}},
        })
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"]["name"], "agent-runs-monitor")
        self.rpc_ndjson(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        ping = self.rpc_ndjson(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping["result"], {})

        tools = self.rpc_ndjson(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        names = [t["name"] for t in tools["result"]["tools"]]
        self.assertEqual(names, ["list_backends", "run_agent", "list_runs", "get_run", "wait_run", "stop_run"])

        unknown = self.rpc_ndjson(proc, {"jsonrpc": "2.0", "id": 4, "method": "nonexistent/method"})
        self.assertEqual(unknown["error"]["code"], -32601)

        proc.stdin.write(b"{not valid json\n")
        proc.stdin.flush()
        parse_err = json.loads(proc.stdout.readline().decode("utf-8"))
        self.assertEqual(parse_err["error"]["code"], -32700)

        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertEqual(proc.stderr.read(), b"")

        # 2. Content-Length framing auto-detection.
        cl_proc = self.spawn_mcp()
        cl_init = self.rpc_cl(cl_proc, {
            "jsonrpc": "2.0", "id": 10, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        })
        self.assertEqual(cl_init["result"]["protocolVersion"], "2024-11-05")
        cl_tools = self.rpc_cl(cl_proc, {"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
        self.assertEqual(len(cl_tools["result"]["tools"]), 6)

    def test_list_backends_and_builtin_codex_run_lifecycle(self):
        proc = self.spawn_mcp()
        is_err, listed = self.call_tool(proc, 1, "list_backends")
        self.assertFalse(is_err)
        by_name = {b["name"]: b for b in listed["backends"]}
        for builtin in ("codex", "agy", "claude"):
            self.assertEqual((by_name[builtin]["type"], by_name[builtin]["installed"]), ("builtin", True))
        self.assertEqual((by_name["custom-echo"]["type"], by_name["custom-echo"]["installed"]), ("custom", True))
        self.assertEqual((by_name["missing-tool"]["type"], by_name["missing-tool"]["installed"]), ("custom", False))

        # Foreground built-in codex run preserves stdout JSON-RPC cleanliness and returns detail.
        is_err, res = self.call_tool(proc, 2, "run_agent", {
            "backend": "codex",
            "prompt": "# MCP Foreground\nCheck fixture run.",
            "workdir": str(self.work),
            "background": False,
        })
        self.assertFalse(is_err, res)
        self.assertEqual((res["kind"], res["state"], res["exit_code"], res["final_preview"]),
                         ("codex", "done", 0, "Sample result."))
        self.assertIsNotNone(res["telemetry"])
        self.assertIn("codex-run", res["resume_cmd"])

        # Inspect & list via MCP tools.
        is_err, ls_res = self.call_tool(proc, 3, "list_runs", {"backend": "codex"})
        self.assertFalse(is_err)
        self.assertTrue(any(r["id"] == res["id"] for r in ls_res["runs"]))

        is_err, show_res = self.call_tool(proc, 4, "get_run", {"run_id": res["id"], "include_prompt": True})
        self.assertFalse(is_err)
        self.assertIn("MCP Foreground", show_res["prompt_preview"])

    def test_background_wait_and_stop_via_mcp(self):
        gate = self.base / "mcp-gate"
        proc = self.spawn_mcp({"STUB_GATE": str(gate)})

        is_err, bg = self.call_tool(proc, 1, "run_agent", {
            "backend": "codex",
            "prompt": "Background wait and stop",
            "workdir": str(self.work),
            "background": True,
        })
        self.assertFalse(is_err, bg)
        run_id = bg["run_id"]
        self.assertTrue(bg["background"])

        # Live filter finds the active run.
        is_err, live = self.call_tool(proc, 2, "list_runs", {"state": "live"})
        self.assertFalse(is_err)
        self.assertEqual([r["id"] for r in live["runs"]], [run_id])

        # wait_run times out cleanly without stopping the run.
        is_err, waited = self.call_tool(proc, 3, "wait_run", {
            "run_id": run_id, "timeout_s": 1, "poll_interval_s": 0.2,
        })
        self.assertFalse(is_err)
        self.assertTrue(waited["timed_out"])
        self.assertFalse(waited["completed"])
        self.assertEqual(waited["runs"][run_id]["state"], "running")

        # stop_run stops the background run cleanly.
        is_err, stopped = self.call_tool(proc, 4, "stop_run", {"run_id": run_id})
        self.assertFalse(is_err, stopped)
        self.assertEqual((stopped["stopped"], stopped["state"], stopped["signal"]), (True, "killed", "TERM"))

        # wait_run now completes immediately on the killed run.
        is_err, settled = self.call_tool(proc, 5, "wait_run", {"run_id": run_id, "timeout_s": 5})
        self.assertFalse(is_err)
        self.assertTrue(settled["completed"])
        self.assertFalse(settled["timed_out"])

        # wait_run stop_on_stalled=True returns immediately for a stalled run.
        self.external("stalled-run", state="running", exit_code=None, ended_at=None)
        self.age(self.artifacts / "stalled-run/events.jsonl", 720)
        is_err, stalled_wait = self.call_tool(proc, 6, "wait_run", {
            "run_id": "stalled-run", "timeout_s": 2, "stop_on_stalled": True,
        })
        self.assertFalse(is_err)
        self.assertTrue(stalled_wait["completed"])
        self.assertEqual(stalled_wait["runs"]["stalled-run"]["state"], "stalled")

    def test_custom_cli_runner_foreground_and_background_stop(self):
        proc = self.spawn_mcp()

        # 1. Foreground custom runner run: GenericLog parses steps & final.md is captured.
        is_err, res = self.call_tool(proc, 1, "run_agent", {
            "backend": "custom-echo",
            "prompt": "# Custom Runner Task\nRun custom echo",
            "workdir": str(self.work),
            "model": "test-model",
            "background": False,
        })
        self.assertFalse(is_err, res)
        self.assertEqual((res["kind"], res["state"], res["exit_code"]), ("custom-echo", "done", 0))
        self.assertEqual(res["final_preview"], "Step 1 from custom\nFinal custom line\n")
        self.assertIsNone(res["resume_cmd"])
        self.assertEqual([(s["kind"], s["text"], s["status"]) for s in res["timeline"]], [
            ("command", "custom-agent -m test-model '# Custom Runner Task\nRun custom echo'", "ok"),
            ("message", "Step 1 from custom", "ok"),
            ("message", "Final custom line", "ok"),
        ])

        # Visible in agent-runs ls too.
        listing = self.data("ls")
        listed = next(r for r in listing["runs"] if r["id"] == res["id"])
        self.assertEqual((listed["kind"], listed["title"], listed["state"]),
                         ("custom-echo", "Custom Runner Task", "done"))

        # 2. Background custom runner (--sleep via mode_flag) can be stopped with stop_run.
        is_err, bg = self.call_tool(proc, 2, "run_agent", {
            "backend": "custom-echo",
            "prompt": "Sleep run",
            "mode": "sleep",
            "workdir": str(self.work),
            "background": True,
        })
        self.assertFalse(is_err, bg)
        is_err, stopped = self.call_tool(proc, 3, "stop_run", {"run_id": bg["run_id"]})
        self.assertFalse(is_err, stopped)
        self.assertEqual((stopped["stopped"], stopped["state"], stopped["signal"]), (True, "killed", "TERM"))

    def test_validation_and_error_paths(self):
        proc = self.spawn_mcp()
        cases = [
            ("run_agent", {"backend": "no-such-backend", "prompt": "hi"}),
            ("run_agent", {"backend": "missing-tool", "prompt": "hi"}),
            ("run_agent", {"backend": "codex", "prompt": ""}),
            ("run_agent", {"backend": "codex", "prompt": "hi", "workdir": str(self.base / "missing-dir")}),
            ("run_agent", {"backend": "agy", "prompt": "hi", "review": "main"}),
            ("run_agent", {"backend": "codex", "prompt": "hi", "yolo": True}),
            ("get_run", {"run_id": "missing-id"}),
            ("stop_run", {"run_id": "missing-id"}),
        ]
        for idx, (tool, args) in enumerate(cases, start=1):
            with self.subTest(tool=tool, args=args):
                is_err, payload = self.call_tool(proc, idx, tool, args)
                self.assertTrue(is_err, payload)
                self.assertTrue("error" in payload or "message" in payload)
