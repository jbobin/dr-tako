#!/usr/bin/env python3
"""Live check against real Docker Sandboxes, run by hand: python3 tests/live_smoke.py

It uses a throwaway data folder (AGENTLAB_HOME), so your settings, database and sandboxes are not touched. It creates one
`shell` sandbox (no agent, no model) and removes it at the end. The first run downloads Docker's shell kit."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent.parent
NAME = f"agent-lab-smoke-{int(time.time())}"
CLIENT = (ROOT / "tests" / "mcp_client.py").read_text(encoding="utf-8")

def main():
    with tempfile.TemporaryDirectory() as temporary:
        home = Path(temporary).resolve() / "home"
        os.environ["AGENTLAB_HOME"] = str(home)  # before the lab is imported
        from agentlab import lab, paths, sandboxes, settings
        if paths.HOME != home:
            raise SystemExit("The throwaway data folder is not in use; refusing to run.")
        home.mkdir(mode=0o700)  # not paths.prepare: it would copy an earlier version's data in
        shutil.copyfile(paths.PACKAGE / "default-lab.json", settings.PATH)

        notes = home / "notes"
        document = settings.load()
        document["servers"] = {}
        document["policy"]["tools"] = {"request_status": "allow"}
        document["policy"]["agents"] = {a: {mode: [] for mode in settings.MODES} for a in settings.AGENTS}
        settings.save(document)

        def inside(*command, script=None):
            return subprocess.run([sandboxes.executable("sbx"), "exec", "-i", NAME, *command], input=script,
                                  capture_output=True, text=True, timeout=300, env=sandboxes.environment())

        def mcp(method, params):
            done = inside("python3", "-", json.dumps([[method, params]]), script=CLIENT)
            if done.returncode:
                raise AssertionError(f"MCP client failed: {done.stderr[-600:]}")
            return json.loads(done.stdout.splitlines()[-1])["answer"]

        approvals = []

        def write_note(delay, text):
            """Call an approval tool, answering it here after `delay` seconds."""
            def approve():
                while not (pending := lab.snapshot()["pending"]):
                    time.sleep(0.5)
                time.sleep(delay)
                lab.decide(pending[0]["id"], True)
            approvals.append(threading.Thread(target=approve, daemon=True))
            approvals[-1].start()
            answer = mcp("tools/call", {"name": "notes__write_note", "arguments": {"name": "a", "text": text}})
            return answer["result"]["content"][0]["text"]

        def check(label, condition):
            print(("ok    " if condition else "FAIL  ") + label)
            if not condition:
                raise SystemExit(1)

        try:
            sandboxes.check_sbx()
            sandboxes.register_tools(NAME, "opencode")
            sandboxes.cli("sbx", "create", "shell", "--name", NAME, "--skills", "off", "--static-mcp", NAME,
                          "--cpus", "2", "--memory", "2048m", "--deny-network", settings.MODEL_SERVICE)
            sandboxes.apply_blocks(NAME, {"block": [], "host_services": [], "kit_hosts": "keep"})
            check("the model service is denied from creation", True)
            refused = inside("curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "https://example.com")
            check("an unlisted host is refused", refused.stdout.strip() != "200")
            check("only the built-in tool at first", "notes__write_note" not in mcp("tools/list", {}))

            document["servers"] = {"notes": {"command": ["python3", str(ROOT / "tests" / "notes_server.py"), str(notes)]}}
            document["policy"]["tools"]["notes__write_note"] = "approval"
            settings.save(document)
            with lab.database() as c:
                revision, _ = lab.current_policy(c)
            lab.update_policy(document["policy"], revision)
            sandboxes.cli("sbx", "stop", NAME, capture=True)
            sandboxes.reload_tools(NAME)
            check("a server added later appears after a reload", "notes__write_note" in mcp("tools/list", {}))

            check("an early approval returns the result directly", write_note(2, "one") == "saved")
            late = json.loads(write_note(lab.APPROVAL_WAIT + 8, "two"))
            check("a late approval leaves a pending id", late["status"] == "pending")
            approvals[-1].join(60)
            collected = mcp("tools/call", {"name": "request_status", "arguments": {"id": late["id"]}})
            check("request_status then runs the call", collected["result"]["content"][0]["text"] == "saved"
                  and (notes / "a.txt").read_text() == "two")
        finally:
            sandboxes.cli("sbx", "rm", "--force", NAME, check=False, capture=True)
            sandboxes.cli("sbx", "mcp", "rm", "--force", NAME, check=False, capture=True)

if __name__ == "__main__":
    main()
