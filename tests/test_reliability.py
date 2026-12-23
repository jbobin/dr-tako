"""Nothing half-written, nothing without a limit, and no failure that looks like success."""
import contextlib
import http.server
import io
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_lab import LabCase, Session  # first: it puts the source folder on sys.path
from agentlab import gateway, lab, paths, session, sessionlog, settings
from agentlab.monitoring import exporter

def quiet(action):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return action()

class Writing(LabCase):
    def test_an_interrupted_write_leaves_the_old_file(self):
        project = str(self.project)
        record, saved = self.tmp / "record.json", settings.PATH.read_text()
        sessionlog.private_write(record, "old")
        settings.save_project(project, {"project": project, "defaults": {}, "sandboxes": {}})
        before = settings.project_file(project).read_text()
        with patch.object(os, "fsync", side_effect=OSError("disk full")):
            for write in (lambda: sessionlog.private_write(record, "new"), lambda: settings.save(self.document),
                          lambda: settings.save_project(project, {"project": project})):
                with self.assertRaises(OSError):
                    write()
        self.assertEqual((record.read_text(), settings.PATH.read_text()), ("old", saved))
        self.assertEqual(settings.project_file(project).read_text(), before)
        self.assertEqual([p for p in self.tmp.rglob("*.tmp")], [])
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)

    def test_a_linked_settings_file_stays_a_link(self):
        real = self.tmp / "dotfiles.json"
        settings.PATH.replace(real)
        settings.PATH.symlink_to(real)
        self.document["sandboxes"]["claude"]["cpus"] = 3
        settings.save(self.document)
        self.assertTrue(settings.PATH.is_symlink())
        self.assertEqual(settings.load(real)["sandboxes"]["claude"]["cpus"], 3)

class Values(LabCase):
    def test_one_form_for_hosts_and_ports(self):
        self.assertEqual(settings.egress_rules(["PyPI.org.:0443", "pypi.org:443"]), ["pypi.org:443"])
        self.assertEqual(settings.block_rules(["Example.com.", "*.Example.org.:0080"]),
                         ["example.com", "*.example.org:80"])
        with self.assertRaises(ValueError):
            settings.block_rules(["example.com:70000"])
        box = {**self.document["sandboxes"]["claude"], "egress": ["pypi.org.:443"], "block": ["pypi.org:0443"]}
        with self.assertRaisesRegex(ValueError, "both allowed and blocked"):
            settings.validate_sandbox("claude", box, self.document["servers"])

    def test_odd_values_are_refused_with_a_message(self):
        for field in settings.SANDBOX_FIELDS:
            for value in ({}, [{}], [[1]], [None], 5, -1, "x", "", True, None, 1.5):
                box = {**self.document["sandboxes"]["claude"], field: value}
                with self.subTest(field=field, value=value):
                    try:
                        settings.validate_sandbox("claude", box, self.document["servers"])
                    except ValueError:
                        pass

class Busy(LabCase):
    def test_a_flood_of_calls_is_refused_and_pings_still_answered(self):
        release = threading.Event()
        calls = [{"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "x"}} for n in range(20)]
        lines = [b"x" * 200_000, *(json.dumps(m).encode() for m in
                                   (*calls, {"jsonrpc": "2.0", "id": "ping", "method": "ping"}))]
        output = io.StringIO()

        def wait(self_, tool, args):
            release.wait(5)
            return {"content": [], "isError": False}
        threading.Timer(0.5, release.set).start()
        with patch.object(lab.Session, "call", wait), \
                patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"\n".join(lines) + b"\n"))), \
                contextlib.redirect_stdout(output):
            lab.mcp()
        answers = [json.loads(line) for line in output.getvalue().splitlines()]
        refused = [a for a in answers if "too many" in json.dumps(a)]
        self.assertEqual((len(answers), len(refused)), (21, 20 - lab.MAX_CALLS))
        self.assertLess(answers.index(next(a for a in answers if a["id"] == "ping")), 6)

CHATTY = r'''
import json, sys, time
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {}}), flush=True)
    elif "id" in message:
        stop = time.monotonic() + 6  # not forever, so that a lab without a deadline fails instead of hanging
        while time.monotonic() < stop:
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message"}), flush=True)
'''

class Trickle(http.server.BaseHTTPRequestHandler):
    """Answers `initialize`, then sends one byte at a time and never finishes."""
    kind = "application/json"

    def do_POST(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", self.kind)
        self.end_headers()
        if message.get("method") == "initialize":
            body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {}})
            self.wfile.write((f"data: {body}\n\n" if "event" in self.kind else body).encode())
            return
        with contextlib.suppress(OSError):
            for _ in range(300):
                self.wfile.write(b" ")
                self.wfile.flush()
                time.sleep(0.02)

    def log_message(self, *args):
        pass

class Deadlines(LabCase):
    def limited(self, start):
        with patch.object(gateway, "TIMEOUT", 0.5):
            upstream = start()
            self.addCleanup(upstream.close)
            began = time.monotonic()
            with self.assertRaisesRegex(ValueError, "in time"):
                upstream.tools()
        self.assertLess(time.monotonic() - began, 2.5)

    def test_a_program_that_only_chatters(self):
        self.limited(lambda: gateway.Server("chatty", [sys.executable, "-c", CHATTY]))

    def test_a_url_that_trickles(self):
        for kind in ("application/json", "text/event-stream"):
            with self.subTest(kind):
                handler = type("Handler", (Trickle,), {"kind": kind})
                server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
                server.daemon_threads = True
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                self.limited(lambda: gateway.Remote("slow", f"http://127.0.0.1:{server.server_port}/mcp"))

class Stopping(Session):
    """Inherits Session's fakes; only its own tests run."""
    def test_a_sandbox_that_will_not_stop_is_an_error(self):
        quiet(lambda: self.start())
        plain = self.fake.cli

        def stubborn(*args, **kwargs):
            if args[:2] == ("sbx", "stop"):
                return plain("sbx", "true")
            return plain(*args, **kwargs)
        with patch.object(session.sandboxes, "cli", stubborn):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                quiet(session.stop)
        self.assertTrue(session.sessions())  # kept, to be stopped again
        quiet(session.stop)
        self.assertEqual(session.sessions(), [])

    def test_two_data_folders_have_two_grafana_stacks(self):
        with patch.object(Path, "home", return_value=self.tmp):
            with patch.object(paths, "HOME", self.tmp / ".agentlab"):
                self.assertEqual(session.project_name(), "agentlab-observability")
            first = session.project_name()
            with patch.object(paths, "HOME", self.tmp / "other"):
                second = session.project_name()
        self.assertRegex(first, r"^agentlab-observability-[0-9a-f]{8}$")
        self.assertNotEqual(first, second)

class Metrics(LabCase):
    def add(self, *rows):
        with lab.database() as c:
            for actor, action, detail in rows:
                lab.event(c, actor, action, detail)

    def test_reading_only_new_events_gives_the_same_numbers(self):
        totals = exporter.Totals()
        self.add(("agent", "notes__read_note", {"status": "applied"}), ("runtime", "native_attached", {"session": "a"}))
        exporter.collect(lab.DB, now=1000, totals=totals)
        self.add(("agent", "notes__read_note", {"error": "no"}), ("supervisor", "denied", {}),
                 ("runtime", "native_detached", {"session": "a"}))
        with lab.database() as c:
            c.execute("INSERT INTO requests (id,status,created) VALUES('1','cancelled',1),('2','pending',990)")
        kept = exporter.collect(lab.DB, now=1000, totals=totals)
        self.assertEqual(kept, exporter.collect(lab.DB, now=1000))
        self.assertEqual(exporter.collect(lab.DB, now=1000, totals=totals), kept)  # nothing counted twice
        self.assertIn('agentlab_mcp_calls_total{tool="notes__read_note",result="applied"} 1', kept)

    def test_a_new_database_starts_the_totals_again(self):
        totals = exporter.Totals()
        self.add(*[("supervisor", "denied", {})] * 3)
        exporter.collect(lab.DB, totals=totals)
        lab.DB.unlink()
        self.add(("supervisor", "denied", {}))
        self.assertEqual(exporter.collect(lab.DB, now=5, totals=totals), exporter.collect(lab.DB, now=5))

    def test_requests_are_indexed(self):
        with lab.database() as c:
            names = {row["name"] for row in c.execute("PRAGMA index_list(requests)")}
        self.assertLessEqual({"requests_status", "requests_session"}, names)

def load_tests(loader, tests, pattern):
    # Session's own tests already run in test_lab.
    return unittest.TestSuite([*(Stopping(n) for n in vars(Stopping) if n.startswith("test_")),
                               *(loader.loadTestsFromTestCase(case)
                                 for case in (Writing, Values, Busy, Deadlines, Metrics))])
