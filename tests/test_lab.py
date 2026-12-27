#!/usr/bin/env python3
"""Offline checks. No sandboxes, containers or models are touched."""
import copy
import http.server
import json
import contextlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dr_tako import desktop
from dr_tako import assistant, cli, configure, doctor, gateway, lab, netwatch, paths, sandboxes, session, settings, wizard
from dr_tako.monitoring import exporter, render
from dr_tako.servers import openalex

def baseline():
    document = settings.load(ROOT / "dr_tako" / "default-lab.json")
    for box in (document["sandboxes"][agent] for agent in settings.MODEL_AGENTS):
        box.update(engine="llamacpp", model="devstral", cpus=2, memory_mb=4096,
                   context_tokens=65536, egress=[], host_services=["localhost:17434"],
                   kit_hosts="keep", block=[], folders=[])
    document["servers"] = {"notes": {"command": ["python3", str(ROOT / "tests" / "notes_server.py"), "unset"]}}
    document["policy"]["tools"] = {"request_status": "allow", "notes__read_note": "allow",
                                   "notes__write_note": "approval"}
    document["policy"]["agents"] = {a: {mode: [] for mode in settings.MODES} for a in settings.AGENTS}
    document["grafana"].update(enabled=True, port=3001, hidden_panels=[])
    return document

def result(stdout=""):
    return SimpleNamespace(stdout=stdout, stderr="", returncode=0)

class Fake:
    """Stands in for sbx and docker compose."""
    def __init__(self):
        self.calls, self.states, self.settings, self.fail_create = [], {}, {}, None
        self.rules, self.refs, self.fail_fetch = [], [], False
        self.mounts, self.added, self.ports = {}, {}, {}  # per sandbox, shaped as sbx reports them
        self.work = {}  # what git says inside a sandbox, by subcommand

    def cli(self, *args, **kwargs):
        self.calls.append(args)
        if args[1:3] == ("settings", "get"):
            return result(self.settings.get(args[3], ""))
        if args[1:3] == ("settings", "set"):
            self.settings[args[3]] = args[4]
        if args[:2] == ("sbx", "exec"):
            self.states[args[2]] = "running"
            if args[3:4] == ("git",):
                return result(self.work.get(args[6], {"rev-parse": "abc", "for-each-ref": "x"}.get(args[6], "")))
        if args[:2] == ("sbx", "create"):
            if args[2] == self.fail_create:
                raise ValueError("boom")
            name = args[args.index("--name") + 1]
            self.states[name] = "running"
            folders = args[3:args.index("--name")]
            self.mounts[name] = [{"host_path": f.removesuffix(":ro"), "container_target": f.removesuffix(":ro"),
                                  "read_only": f.endswith(":ro") or ("--clone" in args and i == 0)}
                                 for i, f in enumerate(folders)]
            self.added[name] = []
            self.ports[name] = [{"host_ip": "127.0.0.1", "host_port": int(args[i + 1].split(":")[2]),
                                 "sandbox_port": int(args[i + 1].split(":")[2]), "protocol": "tcp4"}
                                for i, a in enumerate(args) if a == "--publish"]
        if args[:3] == ("sbx", "--no-input", "mount"):
            path, _, access = args[4].split(":")
            self.added.setdefault(args[3], []).append(
                {"host_path": path, "container_target": path, "read_only": access == "ro"})
        if args[:3] == ("sbx", "--no-input", "umount"):
            self.added[args[3]] = [m for m in self.added.get(args[3], []) if m["host_path"] != args[4]]
        if args[:2] == ("sbx", "inspect"):
            added = self.added.get(args[2], [])
            return result(json.dumps({"host_mounts": self.mounts.get(args[2], []) + added, "runtime_mounts": added,
                                      "kits": []}))
        if args[:3] == ("sbx", "port", "ls"):
            return result(json.dumps(self.ports.get(args[3], [])))
        if args[:2] == ("sbx", "stop"):
            self.states[args[2]] = "stopped"
        if args[:2] == ("sbx", "rm"):
            self.states.pop(args[3], None)
        if args[:3] == ("sbx", "policy", "ls"):
            return result(json.dumps({"rules": self.rules}))
        if args[:4] == ("sbx", "policy", "deny", "network"):
            self.rules.append({"name": "local", "scope": "sandbox:" + args[5], "resource_type": "network",
                               "decision": "deny", "resources": args[6].split(",")})
        if args[:4] == ("sbx", "policy", "allow", "network"):
            self.rules.append({"name": "local", "scope": "sandbox:" + args[5], "resource_type": "network",
                               "decision": "allow", "resources": args[6].split(",")})
        if args[:4] == ("sbx", "policy", "rm", "network"):
            self.rules = [r for r in self.rules if not (r["decision"] == "allow" and args[7] in r["resources"]
                                                        and r.get("scope") == "sandbox:" + args[5])]
        if args[0] == "git":
            if "fetch" in args and self.fail_fetch:
                raise ValueError("no such remote")
            if "for-each-ref" in args:
                return result(self.refs.pop(0) if self.refs else "")
        if args[:2] == ("sbx", "ls"):
            return result(json.dumps([{"name": n, "status": s} for n, s in self.states.items()]))
        if args[:3] == ("sbx", "policy", "log"):
            return result(json.dumps({"allowed": [], "blocked": [{"host": "example.org:443", "count": 1}]}))
        return result()

    def compose(self, *args, **kwargs):
        self.calls.append(("compose", *args))
        if args[0] == "exec":
            return result(json.dumps({"data": {"result": [{"metric": {"alertname": "A", "alertstate": "firing"},
                                                           "values": [[1, "1"], [2, "1"]]}]}}))
        return result({"port": "127.0.0.1:3001\n", "logs": "grafana  | ready\n"}.get(args[0], ""))

async def until(pilot, condition, seconds=20):
    """Wait for something on a screen: a fixed pause is too short on a busy computer."""
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("The screen did not get there in time.")
        await pilot.pause(0.05)

class LabCase(unittest.TestCase):
    """Every test gets its own lab.json, database, run and log folders."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.document = baseline()
        self.fake = Fake()
        self.fake.settings["ssh.agentForwardingEnabled"] = "false"
        for target, name, value in (
                (paths, "HOME", self.tmp / "data"), (paths, "RUN", self.tmp / "run"),
                (gateway, "SECRETS", self.tmp / "data" / "secrets"),  # never your own keys
                (settings, "PATH", self.tmp / "lab.json"), (lab, "STATE", self.tmp / "state"),
                (lab, "DB", self.tmp / "state" / "lab.sqlite"), (session, "RUN", self.tmp / "run"),
                (session, "LOGS", self.tmp / "logs"), (sandboxes, "cli", self.fake.cli),
                (lab, "APPROVAL_WAIT", 0)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.document["servers"]["notes"]["command"][2] = str(self.tmp / "notes")
        settings.save(self.document)
        self.project = (self.tmp / "work").resolve()  # where `dr-tako` is run from
        self.project.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.project)

    def connect(self, agent, sandbox=None):
        connection = lab.Session(sandbox or f"{agent}-box", agent)
        self.addCleanup(connection.pool.close)
        return connection

    def call(self, connection, tool, **args):
        answer = connection.call(tool, args)
        text = answer["content"][0]["text"]
        return text if text in ("saved", "hello") else json.loads(text)

class Settings(LabCase):
    def test_egress_rejects_host_and_private_destinations(self):
        for bad in ("localhost:3001", "127.0.0.1:80", "127.1:80", "10.0.0.5:22", "host.docker.internal:8080",
                    "0x7f.0.0.1:80", "2130706433:80", "nas.local:80", "*.example.com:443", "**"):
            with self.assertRaises(ValueError, msg=bad):
                settings.egress_rules([bad])
        self.assertEqual(settings.egress_rules(["PyPI.org:443", "pypi.org:443"]), ["pypi.org:443"])

    def test_invalid_documents(self):
        codex = self.document["sandboxes"]["codex"]
        for key, value in (("extra", 1), ("grafana", {**self.document["grafana"], "port": 80}),
                           ("grafana", {**self.document["grafana"], "hidden_panels": ["nope"]}),
                           ("sandboxes", {**self.document["sandboxes"], "codex": {**codex, "model": None}}),
                           ("sandboxes", {**self.document["sandboxes"], "codex": {**codex, "engine": ["x"]}})):
            with self.assertRaises(ValueError, msg=(key, value)):
                settings.validate({**self.document, key: value})

    def test_server_commands_are_portable(self):
        self.assertEqual(settings.resolve_command(["python3", "./servers/openalex.py", "--flag"]),
                         [sys.executable, str(paths.HOME / "servers" / "openalex.py"), "--flag"])
        self.assertEqual(settings.resolve_command(["sh"])[0], shutil.which("sh"))
        with self.assertRaises(ValueError):
            settings.validate_servers({"x": {"command": ["bin/server"]}})

    def test_database_and_policy_from_the_old_format(self):
        lab.STATE.mkdir()
        old = {"version": 1, "tools": {"read_sensor": "allow"}, "setpoint": {}, "agents": {}}
        with sqlite3.connect(lab.DB) as c:
            c.executescript("""CREATE TABLE state (id INTEGER PRIMARY KEY, setpoint INTEGER, halted INTEGER);
                INSERT INTO state VALUES(1,25,1);
                CREATE TABLE requests (id TEXT PRIMARY KEY, value INTEGER, status TEXT, created REAL, session TEXT);
                INSERT INTO requests VALUES('a', 28, 'pending', 9e9, NULL);
                CREATE TABLE policy (id INTEGER PRIMARY KEY, revision INTEGER, document TEXT);""")
            c.execute("INSERT INTO policy VALUES(1,4,?)", (json.dumps(old),))
        c.close()
        data = lab.snapshot()
        self.assertEqual((data["revision"], data["policy"], data["pending"]), (5, self.document["policy"], []))
        self.assertTrue(lab.halted())

class Signpost(LabCase):
    """What an agent finds when everything shared is read only."""
    def shared(self, *entries):
        for entry in entries:
            Path(entry.rsplit(":", 1)[0]).mkdir(parents=True, exist_ok=True)
        return {"folders": list(entries)}

    def test_links_and_notes_point_at_the_shared_folders(self):
        one, two = (self.tmp / "a" / "project").resolve(), (self.tmp / "b" / "project").resolve()
        box = self.shared(f"{one}:ro", f"{two}:ro")
        for _ in range(2):  # a second start changes nothing
            self.assertEqual(sandboxes.signpost("s", box, {}), ["project", "project-2"])
        scratch = sandboxes.scratch_folder("s")
        self.assertEqual((os.readlink(scratch / "project"), os.readlink(scratch / "project-2")), (str(one), str(two)))
        for title in ("CLAUDE.md", "AGENTS.md"):
            self.assertIn(f"`{one}` (read only), also `./project/`", (scratch / title).read_text())

    def test_nothing_the_agent_left_is_followed_or_overwritten(self):
        project, outside = (self.tmp / "project").resolve(), self.tmp / "outside"
        box = self.shared(f"{project}:ro")
        outside.write_text("mine")
        scratch = sandboxes.scratch_folder("s")
        scratch.mkdir(parents=True)
        (scratch / "CLAUDE.md").symlink_to(outside)
        (scratch / "AGENTS.md").write_text("the agent's notes")
        (scratch / "project").mkdir()
        self.assertEqual(sandboxes.signpost("s", box, {}), ["project-2"])
        self.assertEqual(outside.read_text(), "mine")
        self.assertFalse((scratch / "CLAUDE.md").is_symlink())
        self.assertEqual((scratch / "AGENTS.md").read_text(), "the agent's notes")
        self.assertFalse((scratch / "project").is_symlink())

    def test_a_read_only_project_gets_the_empty_folder_even_beside_a_writable_one(self):
        results, project = (self.tmp / "results").resolve(), (self.tmp / "project").resolve()
        box = self.shared(f"{project}:ro", f"{results}:rw")
        entries, _ = sandboxes.mounts("s", box, {})
        self.assertEqual(entries, [str(sandboxes.scratch_folder("s")), str(results), f"{project}:ro"])
        entries, _ = sandboxes.mounts("t", {"folders": box["folders"][::-1]}, {})
        self.assertEqual(entries, [str(results), f"{project}:ro"])

    def test_the_note_names_the_project_instructions_only(self):
        project, other = (self.tmp / "project").resolve(), (self.tmp / "other").resolve()
        box = self.shared(f"{project}:ro", f"{other}:rw")
        (project / "AGENTS.md").write_text("rules")
        (other / "CLAUDE.md").write_text("not ours")
        sandboxes.signpost("s", box, {})
        note = (sandboxes.scratch_folder("s") / "CLAUDE.md").read_text()
        self.assertIn(f"follow them: `{project}/AGENTS.md`.", note)
        self.assertNotIn(f"{other}/CLAUDE.md", note)
        self.assertIn(f"`{other}` (read and write)", note)

    def test_added_folders_are_linked_and_unlinked_without_touching_the_agents(self):
        project, data = (self.tmp / "project").resolve(), (self.tmp / "data-set").resolve()
        box = self.shared(f"{project}:ro")
        data.mkdir()
        sandboxes.signpost("s", box, {})
        scratch = sandboxes.scratch_folder("s")
        (scratch / "mine").symlink_to(data)
        self.assertEqual(sandboxes.signpost("s", box, {}, [f"{data}:ro"]), ["project", "data-set"])
        self.assertEqual(sandboxes.signpost("s", box, {}), ["project"])
        self.assertFalse(os.path.lexists(scratch / "data-set"))
        self.assertTrue((scratch / "mine").is_symlink())
        self.assertNotIn(str(data), (scratch / "CLAUDE.md").read_text())

class Models(LabCase):
    """--model and --network."""
    def box(self, agent, *flags):
        return session.chosen_box(self.document, agent, *flags)

    def test_flags_override_lab_json_for_one_session(self):
        self.assertEqual(self.box("claude"), self.document["sandboxes"]["claude"])
        hosted = self.box("claude", "anthropic", "provider")
        self.assertEqual((hosted["engine"], hosted["model"], hosted["host_services"], hosted["kit_hosts"]),
                         ("anthropic", None, [], "block"))
        self.assertEqual(self.box("codex", "openai", "all")["kit_hosts"], "keep")
        for agent, model in (("claude", "openai"), ("codex", "anthropic"), ("claude", "gateway")):
            with self.assertRaises(ValueError, msg=(agent, model)):
                self.box(agent, model)
        self.assertEqual(settings.load(), self.document)

    def test_blocking_leaves_only_the_provider_of_a_hosted_engine(self):
        self.fake.rules.append({"name": "kit:x", "resource_type": "network", "decision": "allow", "resources": [
            "api.anthropic.com:443", "platform.claude.com:443", "claude.com:443", "github.com:443"]})
        self.assertEqual(sandboxes.apply_blocks("x", self.box("claude", "anthropic", "provider")),
                         ["localhost:17434", "github.com:443"])

    def test_gateway_is_registered_and_replaced_when_edited(self):
        self.document["gateway"] = {"url": "https://llm.corp.internal/v1", "wire": "anthropic", "model": "m1"}
        settings.save(self.document)
        box = self.box("claude", "gateway", "provider")
        sandboxes.configure_host(box)
        self.document["gateway"]["url"] = "https://other.example/v1"
        settings.save(self.document)
        sandboxes.configure_host(box)
        name = sandboxes.gateway_provider()
        self.assertNotEqual(name, sandboxes.gateway_provider("https://llm.corp.internal/v1"))  # its own key
        self.assertEqual(json.loads(self.fake.settings["model.providers"])[name],
                         {"url": "https://other.example/v1", "wire": "anthropic"})
        sandboxes.attach("claude", box)
        self.assertEqual(self.fake.calls[-1][-4:], ("--provider", name, "--model", "m1"))

    def test_gateway_url_and_assistant_limits(self):
        good = {"url": "https://llm.example/v1", "wire": "openai", "model": "m"}
        for change in ({"url": "http://llm.example/v1"}, {"url": "https://u:p@llm.example/v1"},
                       {"url": "https://llm.example/v1?key=x"}, {"wire": "grpc"}, {"model": "a b"}):
            with self.assertRaises(ValueError, msg=change):
                settings.validate_gateway({**good, **change})
        with self.assertRaises(ValueError):
            assistant.apply_changes(self.document, {"changes": [{"path": "gateway", "value": good}]})

class Assistant(LabCase):
    def test_proposals_are_allowlisted_and_not_saved(self):
        proposed = assistant.apply_changes(self.document, {"changes": [
            {"path": "sandboxes.codex.memory_mb", "value": 6144},
            {"path": "sandboxes.codex.egress", "value": ["pypi.org:443"]}]})
        self.assertEqual([c["sensitive"] for c in settings.diff(self.document, proposed)], [False, True])
        self.assertEqual(settings.load(), self.document)
        for change in ({"path": "sandboxes.codex.endpoint", "value": "x"}, {"path": "version", "value": 2},
                       {"path": "sandboxes.codex.memory_mb", "value": "lots"},
                       {"path": "sandboxes.codex.egress", "value": ["localhost:1"]}):
            with self.assertRaises(ValueError, msg=change):
                assistant.apply_changes(self.document, {"changes": [change]})
        with self.assertRaises(ValueError):
            assistant.apply_changes(self.document, {"changes": [], "command": "rm"})
        self.assertEqual(assistant.parse('noise {"changes": []} noise'), {"changes": []})

    def test_the_local_model_may_be_on_ollama_but_never_on_its_servers(self):
        served, sent = {"ollama": ["big-cloud", "first", "mine"]}, []
        def post(url, payload):
            sent.append((url, payload["model"]))
            return {"choices": [{"message": {"content": '{"changes": []}'}}]}
        with patch.object(sandboxes, "get_models", lambda engine: served.get(engine, [])), \
                patch.object(assistant, "post_local", post):
            assistant.ask_local("x")
            self.document["sandboxes"]["codex"].update(engine="ollama", model="mine")
            settings.save(self.document)
            assistant.ask_local("x")
            served["ollama"] = ["big-cloud"]
            with self.assertRaisesRegex(ValueError, "on this computer"):
                assistant.ask_local("x")
        url = sandboxes.ENDPOINTS["ollama"] + "/chat/completions"
        self.assertEqual(sent, [(url, "first"), (url, "mine")])

class Interview(LabCase):
    """`dr-tako config chat`: a scripted model, the real validation and the real confirmations."""
    def setUp(self):
        super().setUp()
        self.sent, self.queue = [], iter(())
        self.folder, self.code = self.tmp / "proj", self.tmp / "code"
        self.folder.mkdir()
        self.code.mkdir()
        self.real_turn = assistant.chat_turn
        def turn(history, message, context, backend="local"):
            self.sent.append((len(history), message, context, backend))
            return next(self.queue)
        for target, name, value in ((assistant, "chat_turn", turn), (sandboxes, "discover", lambda: {"os": "Test"})):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def script(self, *replies):
        self.queue = iter(replies)

    def talk(self, answers=(), confirms=(), project=None, backend="local"):
        answered, confirmed, out = iter(["I want to set up an agent", *answers]), iter(confirms), []
        with patch.object(sys, "stdout", SimpleNamespace(write=out.append, flush=lambda: None)):
            result = configure.chat(backend, project, ask=lambda prompt: next(answered),
                                    confirm=lambda prompt: next(confirmed))
        return result, "".join(out)

    def say(self, text, changes=None, done=False):
        return {"say": text, "changes": changes, "done": done}

    def test_the_conversation_saves_what_you_confirm(self):
        self.script(self.say("Which agent?"), self.say("Summary. Agree?"),
                    self.say("Done.", [{"path": "sandboxes.codex.memory_mb", "value": 6144},
                                       {"path": "sandboxes.codex.egress", "value": ["pypi.org:443"]},
                                       {"path": "sandboxes.codex.folders", "value": [f"{self.folder}:ro"]}], True))
        saved, output = self.talk(["codex", "yes"], ["y", "y", "y"])
        self.assertTrue(saved)
        box = settings.load()["sandboxes"]["codex"]
        self.assertEqual((box["memory_mb"], box["egress"], box["folders"]), (6144, ["pypi.org:443"], [f"{self.folder}:ro"]))
        self.assertIn("ACCESS sandboxes.codex.egress", output)
        self.assertEqual([length for length, *_ in self.sent], [0, 2, 4])  # history grows; the lab's facts go first only
        self.assertEqual(self.sent[0][1], "I want to set up an agent")
        self.assertEqual(self.sent[0][2]["scope"], "lab")

    def test_every_access_change_needs_its_own_yes(self):
        self.script(self.say("ok", [{"path": "sandboxes.codex.memory_mb", "value": 6144},
                                    {"path": "sandboxes.codex.egress", "value": ["pypi.org:443"]},
                                    {"path": "sandboxes.codex.folders", "value": [f"{self.folder}:rw"]}], True))
        self.talk([], ["y", "n", "y"])  # ordinary, egress refused, folders accepted
        box = settings.load()["sandboxes"]["codex"]
        self.assertEqual((box["memory_mb"], box["egress"], box["folders"]), (6144, [], [f"{self.folder}:rw"]))

    def test_nothing_is_saved_without_a_yes_or_when_you_quit(self):
        change = [{"path": "sandboxes.codex.memory_mb", "value": 6144}]
        self.script(self.say("ok", change, True))
        self.assertFalse(self.talk([], ["n"])[0])
        self.script(self.say("Which agent?"))
        self.assertFalse(self.talk(["/quit"])[0])
        self.assertEqual(settings.load(), self.document)

    def test_a_refused_proposal_goes_back_to_the_model(self):
        self.script(self.say("ok", [{"path": "sandboxes.codex.folders", "value": ["/:rw"]}], True),
                    self.say("Sorry, which folder?"), self.say("done", [], True))
        saved, output = self.talk(["/quit"])
        self.assertFalse(saved)
        self.assertIn("The lab refused", output)
        self.assertIn("The lab refused your changes", self.sent[1][1])
        for path, value in (("servers.openalex.command", ["rm"]), ("sandboxes.codex.endpoint", "x"), ("version", 9)):
            self.script(self.say("ok", [{"path": path, "value": value}], True), self.say("?"))
            self.assertFalse(self.talk(["/quit"])[0], path)
        self.assertEqual(settings.load(), self.document)

    def test_the_conversation_is_capped(self):
        self.script(*[self.say("more?")] * 40)
        saved, output = self.talk(["x"] * 40)
        self.assertFalse(saved)
        self.assertIn("too long", output)
        self.assertEqual(len(self.sent), assistant.MAX_TURNS)

    def test_a_changed_lab_json_is_not_overwritten(self):
        self.script(self.say("ok", [{"path": "sandboxes.codex.memory_mb", "value": 6144}], True))
        def meanwhile(prompt):
            other = settings.load()
            other["sandboxes"]["claude"]["cpus"] = 3
            settings.save(other)
            return "y"
        with patch.object(sys, "stdout", SimpleNamespace(write=lambda text: None, flush=lambda: None)):
            with self.assertRaises(ValueError):
                configure.chat("local", None, ask=lambda p: "set up codex", confirm=meanwhile)
        self.assertEqual(settings.load()["sandboxes"]["codex"]["memory_mb"], self.document["sandboxes"]["codex"]["memory_mb"])

    def test_the_project_scope_writes_this_folders_file(self):
        project = str(self.folder)
        self.script(self.say("ok", [{"path": "defaults.folders", "value": [f"{self.code}:ro"]},
                                    {"path": "sandboxes.claude.egress", "value": ["pypi.org:443"]}], True))
        saved, _ = self.talk([], ["y", "y"], project=project)
        self.assertTrue(saved)
        written = json.loads(settings.project_file(project).read_text())
        self.assertEqual(written["defaults"]["folders"], [f"{self.code}:ro"])
        self.assertEqual(written["sandboxes"]["claude"]["egress"], ["pypi.org:443"])
        self.assertEqual(self.sent[0][2]["scope"], "project")
        self.assertEqual(settings.load(), self.document)  # lab.json untouched
        # an invalid project proposal (two clones) is refused before anything is written
        self.script(self.say("ok", [{"path": "defaults.folders", "value": [f"{self.code}:clone", f"{self.folder}:clone"]}], True),
                    self.say("?"))
        self.assertFalse(self.talk(["/quit"], [], project=project)[0])
        self.assertEqual(json.loads(settings.project_file(project).read_text()), written)

    def test_claude_needs_a_yes_before_anything_is_sent(self):
        self.script(self.say("never"))
        saved, output = self.talk([], ["n"], backend="claude")
        self.assertFalse(saved)
        self.assertEqual(self.sent, [])
        self.assertIn("Anthropic", output)

    def test_replies_are_checked(self):
        check = assistant.check_turn
        self.assertEqual(check({"say": "hi", "changes": None, "done": False})["done"], False)
        for bad in ({}, {"say": ""}, {"say": "x", "done": "yes"}, {"say": "x", "extra": 1}, {"say": "x", "changes": "no"},
                    {"say": "y" * 5000}, "text", {"say": "x", "changes": [0] * 100, "done": True}):
            with self.assertRaises(ValueError, msg=str(bad)[:30]):
                check(bad)

    def test_the_real_turn_sends_the_briefing_and_the_history(self):
        calls = []
        def local(payload, system, history):
            calls.append((json.loads(payload), system, list(history)))
            return {"say": "ok", "changes": None, "done": False}
        with patch.object(assistant, "ask_local", local):
            self.real_turn([], "hello", {"scope": "lab"})
            self.real_turn([{"role": "user", "content": "x"}], "again", {"scope": "lab"})
        self.assertEqual(calls[0][0], {"context": {"scope": "lab"}, "message": "hello"})
        self.assertEqual(calls[1][0], {"message": "again"})  # the lab's facts are sent once
        self.assertIn("least privilege", calls[0][1].lower())
        self.assertIn("ONE JSON object", calls[0][1])
        replayed = []
        with patch.object(assistant, "ask_claude", lambda payload, system, schema: replayed.append((json.loads(payload), schema))
                          or {"say": "ok", "changes": None, "done": False}):
            self.real_turn([{"role": "user", "content": "x"}], "again", {"scope": "lab"}, "claude")
        self.assertEqual(replayed[0][0]["conversation"], [{"role": "user", "content": "x"}])
        self.assertIs(replayed[0][1], assistant.CHAT_SCHEMA)

    def test_the_briefing_names_every_setting(self):
        text = assistant.briefing()
        for field in settings.SANDBOX_FIELDS:
            self.assertIn(f"`{field}`", text, field)
        for value in (*settings.ENGINES, *settings.CHOICES["kit_hosts"], *settings.MODES, *settings.AGENTS):
            self.assertIn(value, text, value)
        for word in ("approval_ttl_seconds", "allowed_project_paths", ":clone", "closed"):
            self.assertIn(word, text, word)

    def test_the_old_assistant_still_cannot_touch_access_settings(self):
        paths = assistant.editable(self.document)
        self.assertFalse([p for p in paths if p.endswith((".folders", ".image", ".ports"))])
        self.assertTrue([p for p in assistant.editable(self.document, access=True) if p.endswith(".folders")])

    def test_the_command_takes_chat(self):
        parsed = cli.parser().parse_args(["config", "chat", "--claude", "--project"])
        self.assertEqual((parsed.action, parsed.claude, parsed.project), ("chat", True, True))

class Monitoring(LabCase):
    def test_render(self):
        grafana = copy.deepcopy(self.document["grafana"])
        grafana.update(hidden_panels=["Sandbox"], refresh="30s", port=3005,
                       alerts={"approval_age_fraction": 0.5, "denied_calls": 7, "window_minutes": 9})
        env = render.render(grafana, self.tmp / "render")
        board = (self.tmp / "render" / "dashboards" / "dr-tako.json").read_text()
        rules = (self.tmp / "render" / "alerts.yml").read_text()
        self.assertNotIn("Sandbox", [p["title"] for p in json.loads(board)["panels"]])
        self.assertIn("* 0.5)", rules)
        self.assertIn("[9m])) > 7", rules)
        self.assertNotIn("[5m]", rules + board)
        self.assertEqual(env["GRAFANA_PORT"], "3005")

    def test_folders_left_where_files_belong_are_replaced(self):
        """Docker creates an empty folder for a mounted file that has disappeared."""
        output = self.tmp / "render"
        for name in ("exporter.py", "compose.yaml", "alerts.yml", "dashboards/dr-tako.json"):
            (output / name).mkdir(parents=True)
        render.stage(output)
        render.render(self.document["grafana"], output)
        for name in ("exporter.py", "compose.yaml", "alerts.yml", "dashboards/dr-tako.json"):
            self.assertTrue((output / name).is_file(), name)

    def test_exporter(self):
        claude = self.connect("claude")
        self.call(claude, "request_status", id="none")
        self.call(claude, "notes__write_note", name="a", text="x")
        lab.runtime_event("native_attached", {"session": "s1"})
        metrics = exporter.collect(lab.DB)
        for line in ("dr_tako_database_available 1", "dr_tako_pending_approvals 1",
                     'dr_tako_mcp_calls_total{tool="notes__write_note",result="pending"} 1', "dr_tako_unclosed_sessions 1"):
            self.assertIn(line, metrics)

class Network(LabCase):
    DEV = """Inter-|   Receive                |  Transmit
 face |bytes packets |bytes packets
    lo:  999 1 0 0 0 0 0 0  999 1 0 0 0 0 0 0
  eth0:  710 9 0 0 0 0 0 0  206 3 0 0 0 0 0 0
docker0:  50 1 0 0 0 0 0 0   50 1 0 0 0 0 0 0
  sl  local_address rem_address st
   0: 0100007F:0BB8 00000000:0000 0A 0
   1: 0100007F:1F90 0100007F:0BB8 01 0
   0: 00000000000000000000000001000000:0016 00000000000000000000000000000000:0000 0A 0
"""
    RECORD = {"name": "box1", "agent": "opencode", "box": {"folders": ["/tmp/x:ro"]}}

    def test_parse_proc(self):
        data, listening = netwatch.parse_proc(self.DEV)
        self.assertEqual(data, {"in": 710, "out": 206})
        self.assertEqual(listening, [{"address": "127.0.0.1", "port": 3000}, {"address": "::1", "port": 22}])

    def test_exec_only_in_a_running_sandbox(self):
        for state, expected in (("stopped", False), ("running", True)):
            self.fake.states["box1"], self.fake.calls = state, []
            data = netwatch.sample(self.RECORD)
            self.assertEqual(any(call[:2] == ("sbx", "exec") for call in self.fake.calls), expected)
            self.assertEqual(data["running"], expected)

    def test_blocked_hosts_are_not_listed_as_open(self):
        rule = lambda decision, *resources: {"resource_type": "network", "decision": decision, "resources": list(resources)}
        self.fake.rules = [rule("allow", "a.com:443", "*.b.com:443", "x.c.com:443", "localhost:17434"),
                           rule("deny", "a.com:443", "*.b.com:443"), rule("deny", "*.c.com"), rule("deny", "**")]
        self.assertEqual(netwatch.rules("box1"), ["localhost:17434"])

    def test_no_sample_once_stopping(self):
        lab.STATE.mkdir(parents=True, exist_ok=True)
        session.RUN.mkdir(exist_ok=True)
        manifest = {"id": "s", "resources": [self.RECORD]}
        session.save_manifest(manifest)
        self.fake.states["box1"] = "running"
        self.assertTrue(netwatch.step("s"))
        self.assertFalse(netwatch.step("another session"))
        session.save_manifest({**manifest, "stopping": True})
        self.fake.calls = []
        self.assertFalse(netwatch.step("s"))
        self.assertEqual(self.fake.calls, [])

    def test_metrics_limit_hosts(self):
        lab.snapshot()  # creates the database
        hosts = [{"host": f"h{i}.example:443", "verdict": "blocked", "count": 1, "last_seen": "x"} for i in range(80)]
        hosts.append({"host": 'a"b' + "c" * 500, "verdict": "allowed", "count": 5, "last_seen": "2026-01-01T00:00:00+00:00"})
        netwatch.write({"time": 1, "where": "opencode: p (box1)", "sandbox": "box1", "agent": "opencode", "running": True, "failed": [],
                        "destinations": hosts, "rules": ["x:443"], "folders": [{"path": "/p", "access": "rw"}],
                        "ports": [{"host_ip": "127.0.0.1", "host_port": "8", "sandbox_port": "9", "protocol": "tcp4"}],
                        "bytes": {"in": 1, "out": 2}, "listening": [{"address": "::", "port": 80}]})
        self.assertEqual(netwatch.output("box1").stat().st_mode & 0o777, 0o600)
        metrics = exporter.collect(lab.DB)
        self.assertIn('dr_tako_network_requests{sandbox="box1",agent="opencode",where="opencode: p (box1)",host="other",verdict="blocked"} 30', metrics)
        self.assertEqual(metrics.count("dr_tako_network_requests{"), 52)
        self.assertNotIn("c" * 200, metrics)
        for line in ('where="opencode: p (box1)",direction="out"} 2', 'host_port="8"', 'access="rw"'):
            self.assertIn(line, metrics)

class Server(LabCase):
    def test_policy_changes_cancel_what_is_waiting(self):
        claude = self.connect("claude")
        pending = self.call(claude, "notes__write_note", name="a", text="x")
        data = lab.snapshot()
        policy = copy.deepcopy(data["policy"])
        policy["tools"]["notes__read_note"] = "deny"
        lab.update_policy(policy, data["revision"])
        self.assertEqual(self.call(claude, "request_status", id=pending["id"])["status"], "cancelled")
        self.assertIn("error", self.call(claude, "notes__read_note", name="a"))
        with self.assertRaises(ValueError):
            lab.update_policy(policy, data["revision"])

    def test_mcp_round_trip_in_isolated_mode(self):
        """As sbx starts it: isolated, without your environment, told where the data is."""
        home = self.tmp / "elsewhere"
        home.mkdir()
        shutil.copyfile(ROOT / "dr_tako" / "default-lab.json", home / "lab.json")
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": "request_status", "arguments": {"id": "none"}}}]
        start = f"import runpy,sys; sys.path.insert(0, {str(ROOT)!r}); runpy.run_module('dr_tako.lab', run_name='__main__')"
        process = subprocess.run([sys.executable, "-I", "-c", start, "mcp", "--home", str(home)], capture_output=True,
                                 input="".join(json.dumps(m) + "\n" for m in messages), text=True, timeout=30,
                                 env={"HOME": str(self.tmp)})
        answers = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(json.loads(answers[1]["result"]["content"][0]["text"]), {"error": "unknown request"})
        self.assertTrue((home / "state" / "lab.sqlite").is_file())

    def test_pings_are_answered_while_a_call_waits_for_approval(self):
        read, write = os.pipe()
        lines, output = os.fdopen(write, "wb", buffering=0), []
        def send(ident, method, **params):
            lines.write((json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}) + "\n").encode())
        def until(condition):
            deadline = time.time() + 10
            while not (found := condition()):
                self.assertLess(time.time(), deadline)
                time.sleep(0.05)
            return found
        with os.fdopen(read, "rb") as incoming, patch.object(lab, "APPROVAL_WAIT", 30), \
                patch.object(sys, "stdin", SimpleNamespace(buffer=incoming)), \
                patch.object(sys, "stdout", SimpleNamespace(write=output.append, flush=lambda: None)):
            server = threading.Thread(target=lab.mcp, args=("claude-box", "claude"))
            server.start()
            answered = lambda: [json.loads(item)["id"] for item in output if item.startswith("{")]
            send(1, "tools/call", name="notes__write_note", arguments={"name": "a", "text": "hello"})
            request = until(lambda: lab.snapshot()["pending"])[0]["id"]
            send(2, "ping")
            until(lambda: 2 in answered())
            self.assertNotIn(1, answered())
            lab.decide(request, True)
            until(lambda: 1 in answered())
            send(3, "tools/call", name="notes__write_note", arguments={"name": "b", "text": "late"})
            until(lambda: lab.snapshot()["pending"])
            lines.close()  # sbx went away: the waiting call must end without running
            server.join(10)
        self.assertFalse(server.is_alive())
        self.assertEqual(sorted(p.name for p in (self.tmp / "notes").iterdir()), ["a.txt"])

class Sandboxes(LabCase):
    def test_host_settings_merge_once_and_keep_other_providers(self):
        box = self.document["sandboxes"]["codex"]
        other = {"url": "https://model.example/v1", "wire": "openai"}
        self.fake.settings.update({"model.providers": json.dumps({"other": other}),
                                   "feature.model": json.dumps({"enabled": False, "variant": ""})})
        sandboxes.configure_host(box)
        providers = json.loads(self.fake.settings["model.providers"])
        self.assertEqual(providers["other"], other)
        self.assertIn(sandboxes.provider_id(box), providers)
        self.assertTrue(json.loads(self.fake.settings["feature.model"])["enabled"])
        self.assertIn(("sbx", "daemon", "restart"), self.fake.calls)
        self.fake.calls.clear()
        sandboxes.configure_host(box)
        self.assertFalse([c for c in self.fake.calls if c[1:3] == ("settings", "set") or c[1] == "daemon"])

    def test_no_restart_while_a_sandbox_is_active(self):
        self.fake.states["someone-elses"] = "running"
        with self.assertRaises(ValueError):
            sandboxes.configure_host(self.document["sandboxes"]["codex"])
        self.assertNotIn(("sbx", "daemon", "restart"), self.fake.calls)

    def test_launch_and_attach_arguments(self):
        box = {**self.document["sandboxes"]["claude"], "egress": ["pypi.org:443"]}
        sandboxes.configure_host(box)
        self.fake.calls.clear()
        name = sandboxes.launch("claude", box, {})
        create = next(c for c in self.fake.calls if c[:2] == ("sbx", "create"))
        self.assertEqual(create, ("sbx", "create", "claude", "--name", name, "--skills", "off",
                                  "--static-mcp", name, "--cpus", "2", "--memory", "4096m"))
        self.assertEqual(self.fake.calls[-1], ("sbx", "policy", "allow", "network", "--sandbox", name, "pypi.org:443"))
        sandboxes.attach("claude", box)
        self.assertEqual(self.fake.calls[-1],
                         ("sbx", "run", "--name", name, "--provider", sandboxes.provider_id(box), "--model", "devstral"))
        self.assertNotEqual(name, sandboxes.resource_name("claude", {**box, "memory_mb": 6144}))

    def test_blocked_hosts_are_denied_at_creation(self):
        box = {**self.document["sandboxes"]["claude"], "block": ["bad.example:443"], "host_services": []}
        sandboxes.configure_host(box)
        with patch.object(sandboxes, "apply_blocks"):
            sandboxes.launch("claude", box, {})
        create = next(c for c in self.fake.calls if c[:2] == ("sbx", "create"))
        self.assertEqual(create[-4:], ("--deny-network", "bad.example:443", "--deny-network", "localhost:17434"))

    def test_hosted_default_model_gets_only_its_provider(self):
        box = {**self.document["sandboxes"]["claude"], "engine": "anthropic", "model": None}
        name = sandboxes.launch("claude", box, {})
        self.assertEqual(self.fake.calls[-1], ("sbx", "policy", "allow", "network", "--sandbox", name,
                                               sandboxes.CLOUD_DOMAINS["anthropic"]))

def newest():
    return max(session.sessions(), key=lambda m: m["started"], default=None)

class Session(LabCase):
    def setUp(self):
        super().setUp()
        for target, name, value in (
                (session, "preflight", lambda *a: None), (session, "compose_runner", lambda grafana: self.fake.compose),
                (session, "start_netwatch", lambda session_id: self.fake.calls.append(("netwatch", session_id))),
                (sys, "stdout", None),
                (sys, "stderr", None)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, agent="claude"):
        session.start(agent, terminals=False, browser=False)

    def test_start_stop_and_log(self):
        self.start()
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(len(newest()["resources"]), 1)
        self.assertIn(("netwatch", newest()["id"]), self.fake.calls)
        self.call(self.connect("claude", newest()["resources"][0]["name"]), "request_status", id="none")
        report, = session.stop()
        text = report.read_text()
        self.assertIsNone(newest())
        self.assertTrue(lab.halted())
        self.assertEqual(set(self.fake.states.values()), {"stopped"})
        self.assertIn(("compose", "down"), self.fake.calls)
        for expected in ("blocked example.org:443 x1", "agent / request_status: 1", "A (firing)", "Missing sources\n\n- none"):
            self.assertIn(expected, text)
        self.assertEqual((report.parent / "session.jsonl").stat().st_mode & 0o777, 0o600)
        self.assertEqual(session.stop(), [])
        self.start()   # resumes a halt made by stop, reusing the sandboxes
        self.assertFalse(lab.halted())
        name = newest()["resources"][0]["name"]
        self.assertIn(("sbx", "mcp", "load", name, "--sandbox", name), self.fake.calls)  # fresh tool process
        session.stop(remove=True)
        self.assertFalse(self.fake.states)
        self.assertEqual(session.known_sandboxes(), [])

    def test_stop_finishes_when_the_grafana_files_cannot_be_prepared(self):
        self.start()

        def broken(grafana):
            raise IsADirectoryError("exporter.py")
        with patch.object(session, "compose_runner", broken), \
                patch.object(session, "compose_by_name", lambda: self.fake.compose):
            session.stop()
        self.assertEqual(session.sessions(), [])
        self.assertIn(("compose", "down"), self.fake.calls)

    def refreshing(self, outcome, creates=True):
        """sbx whose policy refresh gives `outcome` (raised if an error), and whose create works or not."""
        real = self.fake.cli

        def fake(*args, **kwargs):
            if args == ("sbx", "policy", "refresh"):
                self.fake.calls.append(args)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            if args[:2] == ("sbx", "create") and not creates:
                raise subprocess.CalledProcessError(1, args)
            return real(*args, **kwargs)
        return patch.object(sandboxes, "cli", fake)

    def test_the_policy_is_refreshed_before_a_sandbox_is_made_or_reused(self):
        refresh = ("sbx", "policy", "refresh")
        self.start()
        made = [c[:2] for c in self.fake.calls].index(("sbx", "create"))
        self.assertLess(self.fake.calls.index(refresh), made)
        session.stop()
        self.fake.calls.clear()
        self.start()
        self.assertNotIn(("sbx", "create"), [c[:2] for c in self.fake.calls])
        load = [c[:3] for c in self.fake.calls].index(("sbx", "mcp", "load"))
        self.assertLess(self.fake.calls.index(refresh), load)

    def test_a_failed_refresh_does_not_stop_a_start_that_works(self):
        for outcome in (SimpleNamespace(stdout="", stderr="offline", returncode=1),
                        subprocess.TimeoutExpired("sbx", 30), OSError("gone")):
            with self.subTest(outcome=outcome), self.refreshing(outcome):
                self.start()
                self.assertEqual(newest()["state"], "running")
                session.stop(remove=True)

    def test_a_refused_sandbox_says_why_in_a_few_words(self):
        failed = SimpleNamespace(stdout="", stderr="login service\n unavailable\n", returncode=1)
        for outcome, advised in ((failed, True), (result(), False)):
            with self.subTest(advised=advised), self.refreshing(outcome, creates=False):
                with self.assertRaises(ValueError) as caught:
                    self.start()
                text = str(caught.exception)
                self.assertIn("could not create the sandbox", text)
                self.assertNotIn("--static-mcp", text)
                self.assertEqual("login service unavailable" in text, advised)
                self.assertEqual("sbx login" in text, advised)
                self.assertIsNone(newest())

    def test_start_opens_grafana_and_the_agent_window(self):
        with patch.object(desktop.sys, "platform", "darwin"), patch.object(desktop.subprocess, "run") as run:
            session.start(terminals=True, browser=True)
        opened = [c.args[0] for c in run.call_args_list]
        self.assertEqual(opened[0], ["open", "http://127.0.0.1:3001/d/dr-tako-supervision"])
        self.assertEqual([Path(c[-1]).name for c in opened[1:]],
                         [f"attach-{next(iter(self.fake.states))}.command"])
        session.stop()
        self.assertFalse(list((self.tmp / "run").glob("*.command")))

    def test_start_command_asks_for_approvals_in_its_own_terminal(self):
        for tty, watched in ((True, 1), (False, 0)):
            with patch.object(session, "start"), \
                    patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: tty)), \
                    patch.object(lab, "watch", side_effect=KeyboardInterrupt) as watch:
                cli.main(["run"])  # Ctrl+C leaves the view without an error and without stopping
            self.assertEqual(watch.call_count, watched)

    def test_only_the_selected_agent_starts(self):
        for agent in (None, *settings.AGENTS):
            args = [] if agent is None else [agent]
            cli.main(["run", *args, "--no-terminals", "--no-browser"])
            self.assertEqual([r["agent"] for r in newest()["resources"]], [agent or "opencode"])
            self.assertEqual(list(self.fake.states.values()).count("running"), 1)
            session.stop(remove=True)

    def test_commands(self):
        output = []
        with patch.object(sys, "stdout", SimpleNamespace(write=output.append, flush=lambda: None)):
            cli.main([])
            cli.main(["halt"])
            self.assertTrue(lab.halted())
            cli.main(["resume"])
            self.assertFalse(lab.halted())
            cli.main(["run", "claude", "--no-terminals", "--no-browser"])
            pending = self.call(self.connect("claude"), "notes__write_note", name="a", text="x")["id"]
            cli.main(["status"])
            cli.main(["deny", pending])
            cli.main(["stop"])
        text = "".join(output)
        for expected in ("usage: dr-tako", "Start an agent", pending, "denied", "Stopped claude in"):
            self.assertIn(expected, text)
        self.assertIsNone(newest())
        with self.assertRaises(SystemExit) as failed:
            cli.main(["deny", "no-such-request"])
        self.assertEqual(failed.exception.code, 1)

    def test_manual_halt_stays(self):
        self.start()
        session.stop()
        lab.halt()
        with self.assertRaises(ValueError):
            self.start()

    def test_partial_failure_stops_what_was_created(self):
        self.fake.fail_create = "codex"
        with self.assertRaises(ValueError):
            self.start("codex")
        self.assertIsNone(newest())
        self.assertNotIn("running", self.fake.states.values())
        self.assertIn("start: ValueError: boom", next((self.tmp / "logs").glob("*/summary.md")).read_text())

class SeveralSessions(Session):
    """Two projects at once. Inherits Session's fakes, and only runs its own tests."""
    def two(self):
        for folder, agent in (("one", "claude"), ("two", "codex")):
            (self.tmp / folder).mkdir()
            session.start(agent, terminals=False, browser=False, project=str(self.tmp / folder), share="rw")
        first, second = sorted(session.sessions(), key=lambda m: m["started"])
        names = [m["resources"][0]["name"] for m in (first, second)]
        return first, second, names

    def pend(self, name, agent):
        return self.call(self.connect(agent, name), "notes__write_note", name="a", text="x")["id"]

    def status_of(self, request):
        with lab.database() as c:
            return c.execute("SELECT status FROM requests WHERE id=?", (request,)).fetchone()[0]

    def test_stopping_one_leaves_the_other_working(self):
        first, second, names = self.two()
        requests = [self.pend(names[0], "claude"), self.pend(names[1], "codex")]
        with self.assertRaisesRegex(ValueError, "Several sessions"):
            session.stop(folder=str(self.tmp))
        report, = session.stop(folder=first["project"])
        self.assertEqual([self.status_of(r) for r in requests], ["cancelled", "pending"])
        self.assertFalse(lab.halted())
        self.assertEqual([self.fake.states[n] for n in names], ["stopped", "running"])
        self.assertNotIn(("compose", "down"), self.fake.calls)  # Grafana is shared
        self.assertNotIn(names[1], report.read_text())
        session.stop()
        self.assertEqual((self.status_of(requests[1]), lab.halted()), ("cancelled", True))
        self.assertIn(("compose", "down"), self.fake.calls)

    def test_stop_all_and_what_remove_deletes(self):
        first, second, names = self.two()
        session.stop(remove=True, folder=first["project"])
        self.assertEqual(sorted(self.fake.states), [names[1]])
        self.assertEqual(len(session.stop(everything=True)), 1)
        session.stop(remove=True)  # nothing runs: deleting every sandbox needs --all
        self.assertEqual(session.known_sandboxes(), [names[1]])
        session.stop(remove=True, everything=True)
        self.assertEqual(session.known_sandboxes(), [])

    def test_the_same_sandbox_cannot_run_twice_and_attach_picks_by_folder(self):
        first, second, names = self.two()
        with self.assertRaisesRegex(ValueError, "already running"):
            session.start("claude", terminals=False, browser=False, project=first["project"], share="rw")
        with patch.object(sandboxes, "attach") as attach:
            session.attach("codex")
            session.attach("claude", first["id"])
        self.assertEqual(attach.call_count, 2)
        with self.assertRaises(ValueError):
            session.attach("claude", second["id"])
        with self.assertRaisesRegex(ValueError, "running session"):
            session.remove_named([names[0]])
        session.stop(everything=True)

    def test_approvals_of_one_sandbox_only(self):
        first, second, names = self.two()
        mine, other = self.pend(names[0], "claude"), self.pend(names[1], "codex")
        asked, printed = [], []
        def confirm(prompt):
            asked.append(prompt)
            return "y"
        def later(_):
            raise KeyboardInterrupt
        with patch.object(lab.time, "sleep", later), \
                patch.object(sys, "stdout", SimpleNamespace(write=printed.append, flush=lambda: None)):
            with self.assertRaises(KeyboardInterrupt):
                lab.watch(confirm, only=names[0])
        self.assertEqual(len(asked), 1)
        self.assertIn(f"claude in {first['project']} asks for", "".join(printed))
        self.assertEqual([self.status_of(mine), self.status_of(other)], ["approved", "pending"])

    def test_each_sandbox_has_its_own_network_record(self):
        first, second, names = self.two()
        for manifest in (first, second):
            self.assertTrue(netwatch.step(manifest["id"]))
        metrics = exporter.collect(lab.DB)
        for name, project in zip(names, ("one", "two")):
            self.assertIn(f'sandbox="{name}"', metrics)
            self.assertIn(f": {project} ({name[-4:]})", metrics)
        self.assertEqual(metrics.count("# TYPE dr_tako_sandbox_running gauge"), 1)
        session.stop(folder=first["project"])
        self.assertFalse(netwatch.step(first["id"]))
        self.assertNotIn(names[0], exporter.collect(lab.DB))
        session.stop()

    def test_a_record_of_the_previous_version_is_read(self):
        session.RUN.mkdir(exist_ok=True)
        session.write_json(session.RUN / "session.json", {"id": "old", "resources": [], "started": 1})
        self.assertEqual([m["id"] for m in session.sessions()], ["old"])
        self.assertFalse((session.RUN / "session.json").exists())

    def test_sbx_is_not_reconfigured_under_running_sandboxes(self):
        self.fake.states["other"] = "running"
        box = self.document["sandboxes"]["opencode"]
        with patch.object(sandboxes, "get_setting", return_value="false"), \
                patch.object(sandboxes, "providers", return_value={}):
            with self.assertRaisesRegex(ValueError, "restart"):
                sandboxes.configure_host(box)
        self.assertFalse([c for c in self.fake.calls if c[:3] == ("sbx", "settings", "set")])

for name in [n for n in vars(Session) if n.startswith("test_")]:
    setattr(SeveralSessions, name, None)

class Generic(LabCase):
    """A custom image, published ports and clone mode."""
    def repository(self, name="repo"):
        folder = self.tmp / name
        (folder / ".git").mkdir(parents=True)
        return str(folder.resolve())

    def box(self, **changes):
        return {**self.document["sandboxes"]["claude"], **changes}

    def test_new_fields_are_validated(self):
        servers = self.document["servers"]
        settings.validate_sandbox("claude", self.box(image="myteam/tools:1.2", ports=[3000, 8000]), servers)
        for bad in ({"image": "-x"}, {"image": "has space"}, {"image": ""}, {"image": 3}, {"ports": [80]},
                    {"ports": [3000, 3000]}, {"ports": ["3000"]}, {"ports": [True]}, {"ports": list(range(3000, 3009))},
                    {"ports": 3000}):
            with self.assertRaises(ValueError, msg=bad):
                settings.validate_sandbox("claude", self.box(**bad), servers)

    def test_clone_folders(self):
        repo, servers = self.repository(), self.document["servers"]
        self.assertEqual(settings.shared_folder(f"{repo}:clone", servers), (repo, "clone"))
        other = self.repository("other")
        settings.validate_sandbox("claude", self.box(folders=[f"{repo}:clone", f"{other}:ro"]), servers)
        for bad in ([f"{other}:ro", f"{repo}:clone"], [f"{repo}:clone", f"{other}:clone"]):
            with self.assertRaisesRegex(ValueError, "at most one"):
                settings.validate_sandbox("claude", self.box(folders=bad), servers)
        with self.assertRaisesRegex(ValueError, "Git repository"):
            settings.shared_folder(f"{self.project}:clone", servers)
        with self.assertRaises(ValueError):  # the same refusals as :ro and :rw
            settings.shared_folder("/etc:clone", servers)

    def test_clone_needs_the_top_folder_of_an_ordinary_checkout(self):
        repo, servers = self.repository(), self.document["servers"]
        inner = Path(repo) / "inner"
        inner.mkdir()
        with self.assertRaisesRegex(ValueError, "top folder"):
            settings.shared_folder(f"{inner}:clone", servers)
        linked = self.repository("linked")  # a worktree or a submodule: .git is a file
        (Path(linked) / ".git").rmdir()
        (Path(linked) / ".git").write_text("gitdir: elsewhere\n")
        with self.assertRaisesRegex(ValueError, "ordinary checkout"):
            settings.shared_folder(f"{linked}:clone", servers)
        for folder in (str(inner), linked):  # only a clone is refused
            self.assertEqual(settings.shared_folder(f"{folder}:ro", servers)[1], "ro")

    def test_grafana_shows_without_login_only_to_this_computer_and_only_to_view(self):
        compose = (ROOT / "dr_tako" / "monitoring" / "compose.yaml").read_text()
        for line in ('"127.0.0.1:${GRAFANA_PORT:-3001}:3000"', 'GF_AUTH_ANONYMOUS_ENABLED: "true"',
                     "GF_AUTH_ANONYMOUS_ORG_ROLE: Viewer\n", 'GF_SERVER_ENFORCE_DOMAIN: "true"',
                     "GF_SERVER_DOMAIN: 127.0.0.1\n"):
            self.assertIn(line, compose)

    def test_older_files_load_and_stay_short(self):
        document = copy.deepcopy(self.document)
        for box in document["sandboxes"].values():
            del box["image"], box["ports"]
        self.assertEqual(settings.validate(settings.expand(document))["sandboxes"]["claude"]["ports"], [])
        short = settings.compact(self.document)
        self.assertFalse({"image", "ports"} & set(short["defaults"]))
        self.assertEqual(settings.expand(short), self.document)
        changed = copy.deepcopy(self.document)
        changed["sandboxes"]["codex"].update(image="a/b:1", ports=[4000])
        self.assertEqual(settings.expand(settings.compact(changed)), changed)
        self.assertEqual(settings.compact(changed)["sandboxes"]["codex"], {"image": "a/b:1", "ports": [4000]})

    def test_existing_sandboxes_keep_their_names(self):
        for agent in settings.AGENTS:
            box = self.document["sandboxes"][agent]
            plain = {k: v for k, v in box.items() if k not in settings.OPTIONAL_FIELDS}
            self.assertEqual(sandboxes.resource_name(agent, box), sandboxes.resource_name(agent, plain))
            for change in ({"image": "a:1"}, {"ports": [3000]}):
                self.assertNotEqual(sandboxes.resource_name(agent, {**box, **change}), sandboxes.resource_name(agent, box))

    def test_the_assistant_and_the_diff_treat_them_as_access(self):
        self.assertFalse([p for p in assistant.editable(self.document) if p.endswith((".image", ".ports"))])
        self.assertTrue(all(settings.sensitive(f"sandboxes.claude.{key}") for key in ("image", "ports", "folders")))

    def test_create_arguments(self):
        repo = self.repository()
        box = self.box(image="myteam/tools:1", ports=[3000, 8000], folders=[f"{repo}:clone"])
        sandboxes.configure_host(box)
        sandboxes.launch("claude", box, self.document["servers"])
        create = next(c for c in self.fake.calls if c[:2] == ("sbx", "create"))
        self.assertEqual(create[3], repo)  # sbx refuses ":ro" on a clone's folder
        self.assertEqual(create.count("--clone"), 1)
        self.assertEqual(create[create.index("-t"):create.index("-t") + 4], ("-t", "myteam/tools:1", "--pull", "missing"))
        self.assertEqual([create[i + 1] for i, a in enumerate(create) if a == "--publish"],
                         ["127.0.0.1:3000:3000", "127.0.0.1:8000:8000"])
        self.assertFalse(list((paths.RUN / "workspaces").glob("*")))  # a clone is writable: no scratch folder
        self.fake.calls.clear()
        sandboxes.launch("claude", self.box(), self.document["servers"])
        create = next(c for c in self.fake.calls if c[:2] == ("sbx", "create"))
        self.assertFalse({"-t", "--pull", "--clone", "--publish"} & set(create))

    def test_an_image_without_the_agent_is_reported(self):
        real = self.fake.cli
        for code, warned in ((0, False), (1, True)):
            def cli(*args, **kwargs):
                if args[:2] == ("sbx", "exec"):
                    return SimpleNamespace(stdout="", stderr="", returncode=code)
                return real(*args, **kwargs)
            output = []
            box = self.box(image="a:1", ports=[3000 + code])
            sandboxes.configure_host(box)
            with patch.object(sandboxes, "cli", cli), \
                    patch.object(sys, "stdout", SimpleNamespace(write=output.append, flush=lambda: None)):
                sandboxes.launch("claude", box, self.document["servers"])
            self.assertEqual("no `claude`" in "".join(output) or "has no `claude`" in "".join(output), warned)

    def test_only_unexpected_ports_are_flagged(self):
        port = lambda host, number, inner=None: {"host_ip": host, "host_port": str(number), "sandbox_port": str(inner or number),
                                                  "protocol": "tcp4"}
        found = netwatch.declared([port("127.0.0.1", 3000), port("0.0.0.0", 3000), port("127.0.0.1", 3001),
                                   port("127.0.0.1", 3000, 80)], [3000])
        self.assertEqual([p["declared"] for p in found], [True, False, False, False])
        lab.snapshot()
        netwatch.write({"time": 1, "where": "w", "sandbox": "box1", "agent": "claude", "running": True, "failed": [],
                        "destinations": [], "rules": [], "folders": [], "bytes": None, "listening": [], "ports": found})
        metrics = exporter.collect(lab.DB)
        self.assertEqual(metrics.count('declared="true"'), 1)
        self.assertEqual(metrics.count('declared="false"'), 3)
        alerts = (ROOT / "dr_tako" / "monitoring" / "alerts.yml").read_text()
        self.assertIn('dr_tako_published_port{declared="false"}', alerts)

    def test_clone_flag(self):
        for other in ("--ro", "--no-folder"):
            with self.assertRaises(SystemExit):
                cli.main(["run", "--clone", other])
        with patch.object(session, "start") as start, patch.object(session, "approvals_here"):
            cli.main(["run", "--clone"])
        self.assertEqual(start.call_args.kwargs["share"], "clone")
        origin = {"agent": "claude", "project": "/p", "share": "clone", "model": None, "network": None}
        self.assertIn("--clone", session.command_for(origin))

class CloneSessions(Session):
    """Inherits Session's fakes; only its own tests run."""
    def clone_session(self, remove=False):
        repo = self.project / "repo"
        (repo / ".git").mkdir(parents=True)
        session.start("claude", terminals=False, browser=False, project=str(repo), share="clone")
        return str(repo.resolve()), newest()["resources"][0]["name"]

    def test_commits_are_fetched_before_the_sandbox_stops(self):
        repo, name = self.clone_session()
        self.fake.refs = ["", f"abc refs/sandboxes/{name}/main\n"]
        output = []
        with patch.object(sys, "stdout", SimpleNamespace(write=output.append, flush=lambda: None)):
            session.stop()
        calls = [c for c in self.fake.calls if c[0] == "git" and "fetch" in c or c[:3] == ("sbx", "stop", name)]
        self.assertEqual([c[0] for c in calls], ["git", "sbx"])
        self.assertEqual(calls[0][1:3], ("-C", repo))
        self.assertIn(f"{calls[0][-1]}", f"sandbox-{name}")
        self.assertIn(f"HEAD..refs/sandboxes/{name}/main", "".join(output))

    def test_an_unfetched_clone_is_never_removed(self):
        repo, name = self.clone_session()
        self.fake.fail_fetch = True
        with self.assertRaisesRegex(ValueError, "incomplete"):
            session.stop(remove=True)
        self.assertIn(name, self.fake.states)  # still there, stopped
        self.assertEqual(self.fake.states[name], "stopped")
        self.assertIn(name, session.known_sandboxes())
        self.assertIn("could not be fetched", next((self.tmp / "logs").glob("*/summary.md")).read_text())

    def test_a_clone_that_was_never_created_is_not_fetched(self):
        self.fake.fail_create = "claude"
        repo = self.project / "repo"
        (repo / ".git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            session.start("claude", terminals=False, browser=False, project=str(repo), share="clone")
        self.assertFalse([c for c in self.fake.calls if c[0] == "git"])
        self.assertIn("start: ValueError: boom", next((self.tmp / "logs").glob("*/summary.md")).read_text())
        self.assertNotIn("could not be fetched", next((self.tmp / "logs").glob("*/summary.md")).read_text())

    def test_a_stopped_clone_is_started_for_the_fetch(self):
        repo, name = self.clone_session()
        self.fake.states[name] = "stopped"
        session.stop()
        order = [c[:3] for c in self.fake.calls if c[:3] in (("sbx", "exec", name),) or c[:1] == ("git",)]
        self.assertEqual(order[0], ("sbx", "exec", name))
        self.assertEqual(order[-1][0], "git")

for name in [n for n in vars(Session) if n.startswith("test_")]:
    setattr(CloneSessions, name, None)

class Housekeeping(Session):
    """Notifications, prune, uninstall and the sbx version warning. Inherits Session's fakes."""
    def stale(self, name="dr-tako-stale", share="rw", project=None):
        """A sandbox of the lab that no settings use any more."""
        self.fake.states[name] = "stopped"
        session.save_known(session.known_sandboxes() + [name])
        session.write_json(session.RUN / "origins.json", {**session.origins(), name: {
            "agent": "claude", "model": "local", "network": "model", "project": project or str(self.project), "share": share}})
        return name

    def terminal(self, answer):
        return patch.object(session.sys, "stdin", SimpleNamespace(isatty=lambda: True)), patch("builtins.input", lambda _: answer)

    def test_prune_deletes_only_what_nothing_uses(self):
        self.start()
        session.stop()
        current = session.known_sandboxes()[0]
        stale = self.stale()
        self.assertEqual(list(session.unused_sandboxes()), [stale])
        session.prune(yes=True)
        self.assertEqual(session.known_sandboxes(), [current])
        self.assertIn(current, self.fake.states)
        self.assertNotIn(stale, self.fake.states)

    def test_prune_asks_and_refuses_without_a_terminal(self):
        stale = self.stale()
        with self.assertRaises(ValueError):
            session.prune()
        tty, answer = self.terminal("n")
        with tty, answer:
            session.prune()
        self.assertIn(stale, self.fake.states)
        tty, answer = self.terminal("y")
        with tty, answer:
            session.prune()
        self.assertNotIn(stale, self.fake.states)

    def test_prune_never_deletes_a_running_sessions_sandbox(self):
        self.start()
        running = newest()["resources"][0]["name"]
        session.prune(yes=True)
        self.assertIn(running, self.fake.states)

    def test_prune_keeps_a_clone_it_could_not_fetch(self):
        repo = self.project / "repo"
        (repo / ".git").mkdir(parents=True)
        stale = self.stale(share="clone", project=str(repo))
        self.fake.fail_fetch = True
        with self.assertRaises(SystemExit):
            session.prune(yes=True)
        self.assertIn(stale, self.fake.states)
        self.assertIn(stale, session.known_sandboxes())
        self.fake.fail_fetch = False
        session.prune(yes=True)
        self.assertNotIn(stale, self.fake.states)
        self.assertTrue([c for c in self.fake.calls if c[0] == "git" and "fetch" in c])

    def test_stop_all_remove_keeps_an_unfetched_clone_when_nothing_runs(self):
        repo = self.project / "repo"
        (repo / ".git").mkdir(parents=True)
        stale = self.stale(share="clone", project=str(repo))
        self.fake.fail_fetch = True
        with self.assertRaisesRegex(ValueError, "not removed"):
            session.stop(remove=True, everything=True)
        self.assertIn(stale, self.fake.states)

    def providers(self, **entries):
        self.fake.settings["model.providers"] = json.dumps(entries)

    def test_uninstall_removes_only_the_labs_providers(self):
        self.providers(**{"dr-tako-llamacpp-x": {"u": 1}, "mine": {"u": 2}})
        stale = self.stale()
        session.uninstall(yes=True)
        self.assertEqual(json.loads(self.fake.settings["model.providers"]), {"mine": {"u": 2}})
        self.assertNotIn(stale, self.fake.states)
        self.assertIn(("compose", "down", "--volumes"), self.fake.calls)
        settings_changed = [c for c in self.fake.calls if c[:3] == ("sbx", "settings", "set")]
        self.assertEqual([c[3] for c in settings_changed], ["model.providers"])  # feature.model is left alone

    def test_uninstall_names_the_installer_that_was_used(self):
        for made_by, command in ((None, "pip uninstall"), ("uv-receipt.toml", "uv tool uninstall"),
                                 ("pipx_metadata.json", "pipx uninstall")):
            prefix = self.tmp / f"prefix-{made_by}"
            prefix.mkdir()
            if made_by:
                (prefix / made_by).touch()
            with self.subTest(made_by), patch.object(sys, "prefix", str(prefix)):
                self.assertEqual(session.uninstall_command(), f"{command} dr-tako")

    def test_uninstall_asks_first(self):
        self.providers(**{"dr-tako-llamacpp-x": {"u": 1}})
        stale = self.stale()
        tty, answer = self.terminal("")
        with tty, answer:
            session.uninstall()
        self.assertIn(stale, self.fake.states)
        self.assertIn("dr-tako-llamacpp-x", self.fake.settings["model.providers"])
        self.assertFalse([c for c in self.fake.calls if c[0] == "compose"])

    def test_uninstall_reports_a_failing_step_and_exits_non_zero(self):
        self.providers()
        def broken(*args, **kwargs):
            raise ValueError("docker compose down failed: nope")
        with patch.object(self.fake, "compose", broken), self.assertRaises(SystemExit):
            session.uninstall(yes=True)

    def test_uninstall_keeps_an_unfetched_clone(self):
        self.providers()
        repo = self.project / "repo"
        (repo / ".git").mkdir(parents=True)
        stale = self.stale(share="clone", project=str(repo))
        self.fake.fail_fetch = True
        with self.assertRaises(SystemExit):
            session.uninstall(yes=True)
        self.assertIn(stale, self.fake.states)

    def waiting_request(self):
        claude = self.connect("claude")
        self.call(claude, "notes__write_note", name="a", text="SECRET-ARGUMENT")

    def watch(self, notify, *answers):
        replies = iter(answers)
        def stop(_):
            raise KeyboardInterrupt
        with patch.object(lab.time, "sleep", stop), patch.object(sys, "stdout", None):
            with self.assertRaises(KeyboardInterrupt):
                lab.watch(lambda prompt: next(replies), notify=notify)

    def test_notification_names_agent_and_tool_not_the_arguments_once_per_request(self):
        self.waiting_request()
        seen = []
        self.watch(lambda title, message: seen.append((title, message)), "")
        self.assertEqual(len(seen), 1)
        self.assertIn("claude", seen[0][1])
        self.assertIn("notes__write_note", seen[0][1])
        self.assertNotIn("SECRET-ARGUMENT", "".join(seen[0]))
        self.watch(lambda title, message: seen.append((title, message)), "")  # skipped earlier, a new view: notified again
        self.assertEqual(len(seen), 2)

    def test_no_notification_when_turned_off(self):
        self.waiting_request()
        self.watch(None, "")  # no error, nothing to call

    def test_macos_passes_the_text_as_arguments(self):
        calls = []
        with patch.object(desktop.sys, "platform", "darwin"), patch.object(desktop.subprocess, "run", lambda *a, **k: calls.append(a[0])):
            desktop.notify("Approval needed", 'x" & (do shell script "id") & "')
        command, = calls
        self.assertEqual(command[0], "osascript")
        self.assertNotIn("do shell script", command[2])  # the script itself holds no text of the request
        self.assertEqual(command[-1], 'x" & (do shell script "id") & "')

    def test_linux_needs_a_display_and_notify_send(self):
        calls = []
        run = lambda *a, **k: calls.append(a[0])
        with patch.object(desktop.sys, "platform", "linux"), patch.object(desktop.subprocess, "run", run):
            with patch.dict(desktop.os.environ, {}, clear=True):
                desktop.notify("t", "m")
            self.assertEqual(calls, [])
            with patch.dict(desktop.os.environ, {"DISPLAY": ":0"}), patch.object(desktop.shutil, "which", lambda name: None):
                desktop.notify("t", "m")
            self.assertEqual(calls, [])
            with patch.dict(desktop.os.environ, {"DISPLAY": ":0"}), patch.object(desktop.shutil, "which", lambda name: "/bin/" + name):
                desktop.notify("-t", "m")
        self.assertEqual(calls, [["notify-send", "--", "-t", "m"]])

    def test_the_commands_take_no_notify(self):
        parsed = cli.parser()
        self.assertTrue(parsed.parse_args(["run", "--no-notify"]).no_notify)
        self.assertTrue(parsed.parse_args(["approve", "--no-notify"]).no_notify)
        self.assertTrue(parsed.parse_args(["sandboxes", "prune", "--yes"]).yes)
        self.assertTrue(parsed.parse_args(["uninstall", "--yes"]).yes)

    def test_doctor_warns_about_an_sbx_that_was_not_tested(self):
        def report(version):
            checks = [{"id": "binary-version", "name": "v", "status": "pass", "message": version}]
            fake = lambda *args, **kwargs: result(json.dumps({"checks": checks}))
            with patch.object(sandboxes, "cli", fake), patch.object(sandboxes, "get_setting", lambda key: "false"), \
                    patch.object(doctor.shutil, "which", lambda name: "/bin/" + name), patch.object(doctor.sys, "platform", "darwin"):
                return list(doctor.sbx_checks())
        self.assertFalse([r for r in report("v0.57.3") if r[0] == "warn"])
        for version in ("v0.58.0", "v1.0.0"):
            self.assertTrue([r for r in report(version) if r[0] == "warn" and "not tested" in r[1]], version)

class Platforms(LabCase):
    def run_as(self, platform, display, programs=()):
        with patch.object(desktop.sys, "platform", platform), patch.dict(os.environ, {"DISPLAY": display}), \
                patch.dict(os.environ, {"WAYLAND_DISPLAY": ""}), \
                patch.object(desktop.shutil, "which", lambda name: f"/bin/{name}" if name in programs else None), \
                patch.object(desktop.subprocess, "Popen") as popen, patch.object(desktop.subprocess, "run") as run:
            opened = desktop.open_terminal("/x.command")
            desktop.open_browser("http://here")
        return opened, [list(c.args[0]) for c in popen.call_args_list + run.call_args_list]

    def test_linux_uses_the_first_terminal_found(self):
        opened, commands = self.run_as("linux", ":0", ("gnome-terminal", "xterm", "xdg-open"))
        self.assertTrue(opened)
        self.assertEqual(commands, [["/bin/gnome-terminal", "--", "/x.command"], ["xdg-open", "http://here"]])

    def test_without_a_display_or_a_terminal_nothing_is_opened(self):
        self.assertEqual(self.run_as("linux", "", ("xterm", "xdg-open")), (False, []))
        self.assertEqual(self.run_as("linux", ":0"), (False, []))

    def test_system_folders_of_both_systems_are_refused(self):
        for folder in ("/", "/etc", "/usr/local", "/var", "/dev", "/proc", "/sys", "/boot", "/var/lib", "/run", "/mnt",
                       "/srv", "/home", "/run/user"):
            if os.path.isdir(folder):
                with self.assertRaisesRegex(ValueError, "may not be shared", msg=folder):
                    settings.shared_folder(f"{folder}:ro", {})

    def test_grafana_files_are_readable_whatever_the_umask(self):
        previous = os.umask(0o077)
        try:
            render.stage(self.tmp / "stack")
            render.render(self.document["grafana"], self.tmp / "stack")
        finally:
            os.umask(previous)
        for path in (self.tmp / "stack").rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o755 if path.is_dir() else 0o644, path)

class Approvals(LabCase):
    """The terminal view where requests are approved."""
    def watch(self, *answers):
        replies, asked = iter(answers), []
        def confirm(prompt):
            asked.append(prompt)
            return next(replies)
        def stop(_):
            raise KeyboardInterrupt
        with patch.object(lab.time, "sleep", stop), patch.object(sys, "stdout", None):
            with self.assertRaises(KeyboardInterrupt):
                lab.watch(confirm)
        return asked

    def test_only_an_explicit_yes_approves(self):
        claude, request = self.connect("claude"), None
        for answer, status in (("", "pending"), ("yes please", "pending"), ("n", "denied"), ("y", "saved")):
            if not lab.snapshot()["pending"]:
                request = self.call(claude, "notes__write_note", name="a", text="x")["id"]
            self.assertEqual(len(self.watch(answer)), 1)
            result = self.call(claude, "request_status", id=request)
            self.assertEqual(result if result == "saved" else result["status"], status, answer)

class Configure(LabCase):
    def propose(self, answer):
        changes = {"changes": [{"path": "policy.tools.notes__read_note", "value": "deny"}]}
        with patch.object(assistant, "ask_local", return_value=changes), \
                patch.object(assistant.sandboxes, "discover", return_value={}), patch.object(sys, "stdout", None):
            return configure.ask("deny reading notes", "local", confirm=lambda _: answer)

    def test_proposal_is_saved_only_on_yes(self):
        self.assertFalse(self.propose(""))
        self.assertEqual(settings.load(), self.document)
        self.assertTrue(self.propose("y"))
        self.assertEqual(settings.load()["policy"]["tools"]["notes__read_note"], "deny")
        self.assertIn("denied", self.call(self.connect("claude"), "notes__read_note", name="a")["error"])

    def test_apply_pushes_hand_edits(self):
        lab.snapshot()  # the database starts from the unedited file
        self.document["policy"]["tools"]["notes__write_note"] = "deny"
        settings.save(self.document)
        claude = self.connect("claude")
        self.assertEqual(self.call(claude, "notes__write_note", name="a", text="x")["status"], "pending")
        with patch.object(sys, "stdout", None):
            configure.apply()
        self.assertIn("denied", self.call(claude, "notes__write_note", name="a", text="x")["error"])

class Access(LabCase):
    """Network blocking and shared folders."""
    def kit(self, *hosts):
        self.fake.rules.append({"name": "kit:x", "resource_type": "network", "decision": "allow", "resources": list(hosts)})

    def test_blocking_kit_hosts_leaves_the_model_service(self):
        self.fake.rules.append({"name": "kit:x", "resource_type": "network", "decision": "allow",
                                "resources": ["github.com:443", "localhost:17434"]})
        box = {**self.document["sandboxes"]["claude"], "kit_hosts": "block"}
        self.assertEqual(sandboxes.apply_blocks("box1", box), ["github.com:443"])
        unlisted = {**box, "host_services": []}
        self.assertIn("localhost:17434", sandboxes.apply_blocks("box2", unlisted))
        self.assertNotEqual(sandboxes.resource_name("claude", box), sandboxes.resource_name("claude", unlisted))

    def test_block_kit_hosts_but_keep_egress_and_do_not_repeat(self):
        self.kit("api.anthropic.com:443", "pypi.org:443", "*.example.com:443")
        box = {**self.document["sandboxes"]["claude"], "kit_hosts": "block", "block": ["ads.test"],
               "egress": ["pypi.org:443"]}
        wanted = sandboxes.apply_blocks("x", box)
        self.assertEqual(wanted, ["ads.test", "api.anthropic.com:443", "*.example.com:443"])
        self.fake.calls.clear()
        sandboxes.apply_blocks("x", box)
        self.assertFalse([c for c in self.fake.calls if c[2] == "deny"])

    def test_blocking_fails_closed(self):
        box = {**self.document["sandboxes"]["claude"], "kit_hosts": "block"}
        with self.assertRaises(ValueError):  # no kit rules readable
            sandboxes.apply_blocks("x", box)
        self.kit("*.example.com:443")
        with self.assertRaises(ValueError):  # deny would swallow an egress entry
            sandboxes.apply_blocks("x", {**box, "egress": ["api.example.com:443"]})

    def test_block_validation(self):
        claude = self.document["sandboxes"]["claude"]
        for change in ({"block": ["**"]}, {"egress": ["pypi.org:443"], "block": ["pypi.org"]},
                       {"engine": "gateway", "host_services": []}):
            with self.assertRaises(ValueError, msg=change):
                settings.validate_sandbox("claude", {**claude, **change}, {})

    def test_folders(self):
        home = self.tmp / "home"
        for name in ("work/data", ".ssh", "Library/x", "tools"):
            (home / name).mkdir(parents=True)
        (home / "tools" / "server.py").write_text("")
        (home / "link").symlink_to(home / ".ssh")
        servers = {"t": {"command": [sys.executable, str(home / "tools" / "server.py")]}}
        with patch.object(Path, "home", return_value=home):
            self.assertEqual(settings.shared_folder(f"{home}/work:ro", servers), (str((home / "work").resolve()), "ro"))
            for bad in (f"{home}:ro", "/:ro", f"{self.tmp}:ro", f"{home}/.ssh:ro", f"{home}/link:rw",
                        f"{home}/tools:rw", f"{ROOT}:ro", f"{ROOT}/web:rw",
                        f"{ROOT.parent}:ro", f"{home}/work", "work:ro", f"{home}/missing:ro", "/private/tmp:ro",
                        "/tmp:rw", f"{tempfile.gettempdir()}:ro", "/usr/local:rw", "/etc:ro", "/Applications:ro"):
                with self.assertRaises(ValueError, msg=bad):
                    settings.shared_folder(bad, servers)
            for system in ("darwin", "linux"):  # ~/Library holds credentials on macOS only
                with patch.object(settings.sys, "platform", system):
                    if system == "linux":
                        settings.shared_folder(f"{home}/Library/x:ro", servers)
                    else:
                        with self.assertRaises(ValueError):
                            settings.shared_folder(f"{home}/Library/x:ro", servers)

    def test_folder_arguments_and_assistant_cannot_set_paths(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else None) as folder:
            box = {**self.document["sandboxes"]["claude"], "folders": [folder + ":ro"]}
            sandboxes.configure_host(box)
            name = sandboxes.launch("claude", box, {})
            create = next(c for c in self.fake.calls if c[:2] == ("sbx", "create"))
            scratch = str(paths.RUN / "workspaces" / name)
            self.assertEqual(create[2:6], ("claude", scratch, str(Path(folder).resolve()) + ":ro", "--name"))
            self.addCleanup(shutil.rmtree, scratch)
        for path in ("sandboxes.claude.folders", "servers.x.command"):
            with self.assertRaises(ValueError):
                assistant.apply_changes(self.document, {"changes": [{"path": path, "value": []}]})

class Gateway(LabCase):
    def setUp(self):
        super().setUp()
        self.document["policy"]["agents"]["codex"]["deny"] = ["notes__read_note"]
        settings.save(self.document)
        self.claude = self.connect("claude")

    def test_tools_listed_per_agent(self):
        names = lambda connection: {tool["name"] for tool in connection.tools()} - {t["name"] for t in lab.TOOLS}
        self.assertEqual(names(self.claude), {"notes__read_note", "notes__write_note"})
        self.assertEqual(names(self.connect("codex")), {"notes__write_note"})
        self.assertEqual(names(self.connect(None)), set())

    def test_overrides_and_default_deny(self):
        codex = self.connect("codex")
        self.assertIn("denied", self.call(codex, "notes__read_note", name="a")["error"])
        self.assertIn("denied", self.call(self.claude, "notes__delete_all")["error"])
        self.assertIn("denied", self.call(self.connect(None), "notes__read_note", name="a")["error"])
        self.assertIn("denied", self.call(self.claude, "no_such_tool")["error"])

    def test_approved_call_runs_once_and_only_for_its_sandbox(self):
        note = self.tmp / "notes" / "a.txt"
        pending = self.call(self.claude, "notes__write_note", name="a", text="hello")
        self.assertEqual((pending["status"], note.exists()), ("pending", False))
        self.assertEqual(self.call(self.claude, "request_status", id=pending["id"])["status"], "pending")
        self.assertEqual(lab.snapshot()["pending"][0]["args"], {"name": "a", "text": "hello"})
        self.assertEqual(lab.decide(pending["id"], True), "approved")
        self.assertFalse(note.exists())  # the supervisor process never runs server code
        self.assertIn("error", self.call(self.connect("opencode"), "request_status", id=pending["id"]))
        self.assertEqual(self.call(self.claude, "request_status", id=pending["id"]), "saved")
        note.unlink()
        self.assertEqual(self.call(self.claude, "request_status", id=pending["id"])["status"], "done")
        self.assertFalse(note.exists())
        self.assertTrue(self.claude.call("notes__read_note", {"name": "missing"})["isError"])

    def test_halt_blocks_calls_and_cancels_approvals(self):
        pending = self.call(self.claude, "notes__write_note", name="a", text="x")
        lab.decide(pending["id"], True)
        lab.halt()
        self.assertEqual(self.call(self.claude, "request_status", id=pending["id"])["status"], "cancelled")
        self.assertIn("halted", self.call(self.claude, "notes__write_note", name="b", text="x")["error"])
        self.assertFalse((self.tmp / "notes").exists())

    def test_pending_limit_and_audit(self):
        for index in range(lab.MAX_PENDING):
            self.assertEqual(self.call(self.claude, "notes__write_note", name=f"n{index}", text="x")["status"], "pending")
        self.assertIn("too many", self.call(self.claude, "notes__write_note", name="z", text="x")["error"])
        self.call(self.claude, "notes__write_note", name="z", text="y" * 9000)
        for event in lab.snapshot()["events"]:
            self.assertLessEqual(len(event["detail"].get("arguments", "")), lab.MAX_LOGGED_ARGS)
        self.assertIn('tool="notes__write_note",result="pending"} 5', exporter.collect(lab.DB))

    def test_one_sandbox_does_not_use_up_the_requests_of_another(self):
        for index in range(lab.MAX_PENDING):
            self.call(self.claude, "notes__write_note", name=f"n{index}", text="x")
        other = self.connect("claude", "another-project")
        self.assertEqual(self.call(other, "notes__write_note", name="a", text="x")["status"], "pending")

    def test_arguments_cut_in_the_log_say_so(self):
        self.call(self.claude, "notes__write_note", name="a", text="x" * 5000)
        self.call(self.claude, "notes__write_note", name="a", text="short")
        short, long = [e["detail"] for e in lab.snapshot()["events"] if e["action"] == "notes__write_note"][:2]
        self.assertTrue(long["arguments_cut"])
        self.assertGreater(long["arguments_size"], 5000)
        self.assertNotIn("arguments_cut", short)

    def test_a_slow_server_does_not_hold_up_another(self):
        pool = gateway.Pool({"slow": {}, "fast": {}})
        pool.running = {name: SimpleNamespace(close=lambda: None) for name in pool.commands}
        started, release, answered = threading.Event(), threading.Event(), threading.Event()
        slow = threading.Thread(target=pool.use, args=("slow", lambda _: (started.set(), release.wait(20))))
        fast = threading.Thread(target=pool.use, args=("fast", lambda _: answered.set()))
        slow.start()
        try:
            self.assertTrue(started.wait(10))
            fast.start()
            self.assertTrue(answered.wait(10))
        finally:
            release.set()
            slow.join()
            fast.join()
        pool.close()
        self.assertEqual(pool.running, {})

    def test_server_code_is_found_wherever_the_command_names_it(self):
        code = (self.tmp / "my code").resolve()
        (code / "venv").mkdir(parents=True)
        (code / "s.py").write_text("")
        (code / "venv" / "python").symlink_to(sys.executable)
        for command in (["python3", f"{code}/s.py"], ["uv", "run", f"--directory={code}", "s.py"], ["make", f"-C{code}"],
                        ["sh", "-c", f"cd '{code}' && python3 s.py"], ["sh", "-c", f"python3 \"{code}/s.py\" --x"],
                        ["sh", "-c", "cd " + str(code).replace(" ", "\\ ") + "; ./s.py"],
                        ["docker", "run", "-v", f"{code}:/app:ro", "image"], ["uvx", "--from", f"file://{code}", "s"],
                        ["docker", "run", "--mount", f"type=bind,source={code},target=/app", "image"]):
            self.assertIn(code, settings.server_paths({"x": {"command": command}}), command)
        self.assertIn(code / "venv", settings.server_paths({"x": {"command": [f"{code}/venv/python", "-m", "s"]}}))
        with patch.dict(os.environ, {"HOME": str(self.tmp)}):
            for start in ("~", "$HOME", "${HOME}"):
                self.assertTrue(any(path.name == "my code" for path in settings.server_paths(
                    {"x": {"command": ["sh", "-c", f"cd {start}/my\\ code && ./s.py"]}})), start)
        for harmless in ("https://example.com/usr", "a / b", "s/usr/x/", "--root=/"):
            self.assertEqual(settings.named_paths(harmless), [], harmless)

    def test_broken_server_and_secret_permissions(self):
        self.document["servers"]["notes"]["command"] = ["/usr/bin/false"]
        settings.save(self.document)
        broken = self.connect("claude")
        self.assertEqual(len(broken.tools()), len(lab.TOOLS))
        self.assertIn("failed", self.call(broken, "notes__read_note", name="a")["error"])
        secrets = self.tmp / "secrets"
        secrets.mkdir()
        (secrets / "x.env").write_text("TOKEN=1\n")
        (secrets / "x.env").chmod(0o644)  # whatever your umask
        with patch.object(gateway, "SECRETS", secrets):
            with self.assertRaises(ValueError):
                gateway.secrets_for("x")
            (secrets / "x.env").chmod(0o600)
            self.assertEqual(gateway.secrets_for("x"), {"TOKEN": "1"})
            first, second = {"url": "https://a.example"}, {"url": "https://b.example"}
            self.assertEqual(gateway.secrets_for("x", first), {"TOKEN": "1"})
            with self.assertRaisesRegex(ValueError, "was used for"):
                gateway.secrets_for("x", second)
            (secrets / "x.for").unlink()  # your confirmation
            self.assertEqual(gateway.secrets_for("x", second), {"TOKEN": "1"})

    def answered(self, action):
        """A write call during which the supervisor does `action` to the waiting request."""
        def sleep(_):
            for row in lab.snapshot()["pending"]:
                action(row["id"])
        with patch.object(lab, "APPROVAL_WAIT", 30), patch.object(lab.time, "sleep", sleep):
            return self.claude.call("notes__write_note", {"name": "a", "text": "hello"})

    def test_an_answer_while_the_call_waits_returns_in_one_step(self):
        note = self.tmp / "notes" / "a.txt"
        denied = self.answered(lambda request: lab.decide(request, False))
        self.assertTrue(denied["isError"])
        self.assertIn("denied", denied["content"][0]["text"])
        self.assertFalse(note.exists())
        self.assertEqual(self.answered(lambda request: lab.decide(request, True))["content"][0]["text"], "saved")
        self.assertEqual(note.read_text(), "hello")
        note.unlink()
        halted = self.answered(lambda request: lab.halt())
        self.assertIn("cancelled", halted["content"][0]["text"])
        self.assertFalse(note.exists())

class DataFolder(LabCase):
    def old_home(self):
        """A data folder as kept under the earlier name."""
        old = self.tmp / "old-home"
        for folder in ("state", "logs/one", "secrets", "projects", "run/sessions"):
            (old / folder).mkdir(parents=True)
        document = json.loads((ROOT / "dr_tako" / "default-lab.json").read_text())
        document["servers"] = {"openalex": {"command": ["python3", "-I", "-m", "agentlab.servers.openalex"]},
                               "web": {"url": "https://example.com/mcp"}}
        (old / "lab.json").write_text(json.dumps(document))
        with contextlib.closing(sqlite3.connect(old / "state" / "lab.sqlite")) as c, c:
            c.execute("CREATE TABLE kept (value)")
            c.execute("INSERT INTO kept VALUES (1)")
        for name in ("logs/one/summary.md", "projects/demo.json", "secrets/web.env", "ui.json", "grafana-password",
                     "run/halted-by-stop", "run/resources.json"):
            (old / name).write_text(name)
        return old

    def prepare(self, old):
        config = paths.HOME / "lab.json"
        with patch.object(paths, "OLD_HOME", old), patch.object(paths, "DEFAULT_HOME", paths.HOME), \
                patch.object(sys, "stdout", None):
            paths.prepare(config)
        return json.loads(config.read_text())

    def test_first_run_copies_the_folder_of_the_earlier_name(self):
        old = self.old_home()
        before = {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}
        document = self.prepare(old)
        self.assertEqual(document["servers"]["openalex"]["command"][-1], "dr_tako.servers.openalex")
        for name in ("logs/one/summary.md", "projects/demo.json", "secrets/web.env", "ui.json", "grafana-password",
                     "run/halted-by-stop"):
            self.assertEqual((paths.HOME / name).read_text(), name)
        with contextlib.closing(sqlite3.connect(paths.HOME / "state" / "lab.sqlite")) as c:
            self.assertEqual(c.execute("SELECT value FROM kept").fetchone(), (1,))
        self.assertFalse((paths.HOME / "run" / "resources.json").exists())  # old sandboxes are left alone
        self.assertEqual({p: p.read_bytes() for p in old.rglob("*") if p.is_file()}, before)
        self.assertEqual(self.prepare(old), document)  # only once

    def test_a_named_folder_never_takes_the_old_one(self):
        old = self.old_home()
        with patch.object(paths, "OLD_HOME", old), patch.object(paths, "DEFAULT_HOME", self.tmp / "elsewhere"), \
                patch.object(sys, "stdout", None):
            paths.prepare(paths.HOME / "lab.json")
        self.assertEqual(sorted(p.name for p in paths.HOME.iterdir()), ["choose-model", "lab.json"])

    def test_first_run_without_an_old_folder_uses_the_defaults(self):
        document = self.prepare(self.tmp / "site-packages")
        settings.validate(settings.expand(document))
        self.assertTrue((paths.HOME / "choose-model").exists())
        self.assertEqual(paths.HOME.stat().st_mode & 0o777, 0o700)

    def test_sandboxes_are_listed_and_removed_by_name(self):
        session.save_known(["dr-tako-old"])
        current = sandboxes.resource_name("claude", self.document["sandboxes"]["claude"])
        session.save_known(["dr-tako-old", current])
        session.write_json(session.RUN / "origins.json", {current: {
            "agent": "claude", "project": None, "share": None, "model": None, "network": None}})
        self.fake.states.update({"dr-tako-old": "stopped", current: "stopped", "someone-elses": "running"})
        output = []
        with patch.object(sys, "stdout", SimpleNamespace(write=output.append, flush=lambda: None)), \
                patch.object(sys, "stderr", None):
            cli.main(["sandboxes", "ls"])
            with self.assertRaises(SystemExit):
                cli.main(["sandboxes", "rm", "someone-elses"])
            cli.main(["sandboxes", "rm", "dr-tako-old"])
        text = "".join(output)
        self.assertIn("older settings", text)
        self.assertIn("used by `dr-tako run claude --no-folder`", text)
        self.assertEqual(session.known_sandboxes(), [current])
        self.assertEqual(set(self.fake.states), {current, "someone-elses"})

class Projects(LabCase):
    def setUp(self):
        super().setUp()
        for target, name, value in ((session, "preflight", lambda *a: None),
                                    (session, "compose_runner", lambda grafana: self.fake.compose),
                                    (session, "start_netwatch", lambda session_id: None)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_lab(self, *flags):
        """`dr-tako run claude ...` then stop; returns (folders of the sandbox, everything printed)."""
        output = []
        stream = SimpleNamespace(write=output.append, flush=lambda: None)
        with patch.object(sys, "stdout", stream), patch.object(sys, "stderr", stream), \
                patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: False)):
            cli.main(["run", "claude", "--no-terminals", "--no-browser", *flags])
            box = newest()["resources"][0]["box"]
            cli.main(["stop"])
        time.sleep(1)  # session IDs have one-second resolution
        return box, "".join(output)

    def test_the_current_folder_is_shared(self):
        box, text = self.run_lab()
        self.assertEqual(box["folders"], [f"{self.project}:rw"])
        self.assertIn(f"Sharing {self.project} (read and write)", text)
        create = next(c for c in self.fake.calls if c[:2] == ("sbx", "create"))
        self.assertEqual(create[3], str(self.project))  # first, so the agent starts there
        self.assertEqual(self.run_lab("--ro")[0]["folders"], [f"{self.project}:ro"])
        self.assertEqual(self.run_lab("--no-folder")[0]["folders"], [])
        other = self.tmp / "other"
        other.mkdir()
        os.chdir(other)
        self.run_lab()
        self.assertEqual(len(session.known_sandboxes()), 4)  # one per folder and access

    def test_refused_folders_stop_the_start(self):
        for folder in (ROOT, paths.code()):
            os.chdir(folder)
            with self.assertRaises(SystemExit):
                self.run_lab()
            self.assertFalse(session.known_sandboxes())

    def test_project_settings_stay_outside_the_project(self):
        with patch.object(sys, "stdout", None):
            cli.main(["project"])
        path = settings.project_file(str(self.project))
        self.assertEqual(path.parent, paths.HOME / "projects")
        self.assertFalse(list(self.project.iterdir()))
        path.write_text(json.dumps({"defaults": {"memory_mb": 2048}, "sandboxes": {"claude": {"egress": ["pypi.org:443"]}}}))
        box, _ = self.run_lab()
        self.assertEqual((box["memory_mb"], box["egress"]), (2048, ["pypi.org:443"]))
        self.assertEqual(settings.project_overrides(str(self.project), "codex"), {"memory_mb": 2048})
        for bad in ({"policy": {}}, {"defaults": {"nope": 1}}, {"sandboxes": {"vim": {}}}, {"defaults": {"egress": ["*:443"]}}):
            path.write_text(json.dumps(bad))
            with self.assertRaises(SystemExit, msg=bad):
                self.run_lab()

    def test_a_changed_setting_names_the_sandbox_left_behind(self):
        _, first = self.run_lab()
        old = session.known_sandboxes()[0]
        self.assertNotIn("is not reused", first)
        self.assertNotIn("is not reused", self.run_lab("--ro")[1])  # other access, not a changed setting
        self.document["sandboxes"]["claude"]["memory_mb"] = 6144
        settings.save(self.document)
        text = self.run_lab()[1]
        self.assertIn(f"dr-tako sandboxes rm {old}", text)

class Format(LabCase):
    def test_the_file_is_short_and_reads_back_the_same(self):
        self.document["sandboxes"]["codex"]["memory_mb"] = 6144
        self.document["policy"]["agents"]["codex"]["deny"] = ["notes__read_note"]
        settings.save(self.document)
        stored = json.loads(settings.PATH.read_text())
        self.assertEqual((stored["version"], stored["sandboxes"]),
                         (3, {"claude": {}, "codex": {"memory_mb": 6144}, "opencode": {}}))
        self.assertEqual(stored["policy"]["agents"], {"codex": {"deny": ["notes__read_note"]}})
        self.assertEqual(settings.load(), self.document)
        del stored["sandboxes"], stored["policy"]["agents"]
        settings.PATH.write_text(json.dumps(stored))
        self.assertEqual(settings.load()["sandboxes"]["codex"]["memory_mb"], 4096)

    def test_version_2_is_rewritten_once_and_kept(self):
        old = {**self.document, "version": 2}
        settings.PATH.write_text(json.dumps(old))
        self.assertEqual(settings.load(), self.document)
        with patch.object(sys, "stdout", None):
            settings.upgrade()
            settings.upgrade()
        self.assertEqual(json.loads(settings.PATH.with_name("lab.json.v2").read_text()), old)
        self.assertEqual(json.loads(settings.PATH.read_text())["version"], 3)
        self.assertEqual(settings.load(), self.document)

class Agents(LabCase):
    def test_own_account_agents_take_no_model_settings(self):
        shell, copilot = (self.document["sandboxes"][a] for a in ("shell", "copilot"))
        self.assertEqual((shell["engine"], shell["model"], shell["host_services"], shell["kit_hosts"]),
                         ("builtin", None, [], "block"))
        self.assertEqual(copilot["kit_hosts"], "keep")
        for agent, change in (("shell", {"engine": "llamacpp", "model": "x"}), ("claude", {"engine": "builtin"}),
                              ("cursor", {"model": "x"})):
            with self.assertRaises(ValueError, msg=(agent, change)):
                settings.validate_sandbox(agent, {**self.document["sandboxes"][agent], **change}, {})
        with self.assertRaises(ValueError):
            session.chosen_box(self.document, "shell", "anthropic")
        self.assertEqual(sandboxes.host_settings(shell), ({}, None))

    def test_an_older_file_and_policy_still_load(self):
        old = copy.deepcopy(self.document)
        old["version"] = 2
        for agent in settings.OWN_ACCOUNT_AGENTS:
            del old["sandboxes"][agent], old["policy"]["agents"][agent]
        settings.PATH.write_text(json.dumps(old))
        self.assertEqual(settings.load(), self.document)
        settings.validate_policy(old["policy"])

    def test_a_shell_has_no_model_and_no_kit_hosts(self):
        box = self.document["sandboxes"]["shell"]
        name = sandboxes.launch("shell", box, {})  # no rules from the kit: not an error for a shell
        sandboxes.attach("shell", box)
        self.assertEqual(self.fake.calls[-1], ("sbx", "run", "--name", name))
        with self.assertRaises(ValueError):
            sandboxes.apply_blocks(name, self.document["sandboxes"]["copilot"] | {"kit_hosts": "block"}, "copilot")

class Setup(LabCase):
    def test_choosing_a_model(self):
        served = lambda engine: ["qwen"] if engine == "ollama" else []
        paths.HOME.mkdir()
        (paths.HOME / "choose-model").touch()
        with patch.object(sandboxes, "get_models", served), patch.object(sys, "stdout", None):
            wizard.choose_model(lambda prompt: "")
            self.assertEqual(settings.load(), self.document)
            self.assertFalse((paths.HOME / "choose-model").exists())
            answers = iter(["9", "x", "2"])
            wizard.choose_model(lambda prompt: next(answers))
            box = settings.load()["sandboxes"]
            self.assertEqual([(box[a]["engine"], box[a]["model"], box[a]["host_services"]) for a in settings.MODEL_AGENTS],
                             [("anthropic", None, []), ("openai", None, []), ("anthropic", None, [])])
            wizard.choose_model(lambda prompt: "1")
        self.assertEqual(settings.load()["sandboxes"]["codex"]["model"], "qwen")

    def test_a_model_on_ollamas_servers_is_not_called_local(self):
        with patch.object(sandboxes, "get_models", lambda engine: ["big:cloud", "qwen"] if engine == "ollama" else []):
            cloud, local = [label for label, _ in wizard.choices()[:2]]
        self.assertIn("Ollama's servers", cloud)
        self.assertNotIn("this machine", cloud)
        self.assertIn("this machine", local)

    def test_doctor_reports_each_problem_with_a_fix(self):
        report = {"checks": [{"id": "auth", "name": "Authentication", "status": "fail", "message": "not signed in",
                              "hint": "run sbx login"}]}
        def cli_(*args, **kwargs):
            if args[:2] == ("sbx", "diagnose"):
                return result(json.dumps(report))
            return self.fake.cli(*args, **kwargs)
        output = []
        with patch.object(sandboxes, "cli", cli_), patch.object(sandboxes, "get_models", lambda engine: []), \
                patch.object(doctor.shutil, "which", lambda name: name), \
                patch.object(sys, "stdout", SimpleNamespace(write=output.append, flush=lambda: None)):
            self.assertFalse(doctor.run(self.project))
        text = "".join(output)
        for expected in ("run sbx login", "devstral is not served", "dr-tako setup", "server notes: program found",
                         "this folder can be shared"):
            self.assertIn(expected, text)

class RemoteServer(LabCase):
    """A server reached over HTTP, here on loopback."""
    def setUp(self):
        super().setUp()
        seen = self.seen = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((message.get("method"), dict(self.headers)))
                if self.path == "/moved":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:1/")
                    self.end_headers()
                    return
                if "id" not in message or "method" not in message:
                    self.send_response(202)
                    self.end_headers()
                    return
                result = {"initialize": {"protocolVersion": "2025-06-18"},
                          "tools/list": {"tools": [{"name": "find", "inputSchema": {"type": "object"}}]},
                          "tools/call": {"content": [{"type": "text", "text": "hello"}]}}[message["method"]]
                answer = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})
                stream = message["method"] == "tools/call"
                if stream:  # a ping first, then the answer, as events
                    ping = json.dumps({"jsonrpc": "2.0", "id": "p", "method": "ping"})
                    answer = f"data: {ping}\n\ndata: {answer}\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                self.send_header("Mcp-Session-Id", "s1")
                self.end_headers()
                self.wfile.write(answer.encode())
            def do_DELETE(self):
                seen.append(("DELETE", dict(self.headers)))
                self.send_response(204)
                self.end_headers()
            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/mcp"
        (self.tmp / "secrets").mkdir()
        token = self.tmp / "secrets" / "web.env"
        token.write_text("MCP_TOKEN=abc\n")
        token.chmod(0o600)
        patcher = patch.object(gateway, "SECRETS", self.tmp / "secrets")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_calls_go_through_the_lab_with_its_token(self):
        self.document["servers"] = {"web": {"url": self.url}}
        self.document["policy"]["tools"] = {"request_status": "allow", "web__find": "allow"}
        self.document["policy"]["agents"]["codex"]["deny"] = []
        settings.save(self.document)
        claude = self.connect("claude")
        self.assertIn("web__find", [tool["name"] for tool in claude.tools()])
        self.assertEqual(self.call(claude, "web__find"), "hello")
        claude.pool.close()
        methods = [method for method, _ in self.seen]
        self.assertEqual(methods, ["initialize", "notifications/initialized", "tools/list", "tools/call", None, "DELETE"])
        for method, headers in self.seen:
            self.assertEqual(headers["Authorization"], "Bearer abc", method)
        self.assertEqual(self.seen[-1][1]["Mcp-Session-Id"], "s1")

    def test_redirects_and_unsafe_addresses_are_refused(self):
        with self.assertRaises(OSError):
            gateway.Remote("web", self.url.replace("/mcp", "/moved"))
        for url in ("http://example.com/mcp", "https://user:pw@example.com/mcp", "ftp://example.com", "https:///x"):
            with self.assertRaises(ValueError, msg=url):
                settings.validate_servers({"web": {"url": url}})
        settings.validate_servers({"web": {"url": "https://mcp.example.com/v1/mcp"}})
        self.assertEqual(settings.server_paths({"web": {"url": "https://mcp.example.com/mcp"}}), [])

class OpenAlex(unittest.TestCase):
    def test_tools_and_allowed_paths(self):
        work = {"id": "https://openalex.org/W1", "title": "T", "abstract_inverted_index": {"world": [1], "Hello": [0]},
                "authorships": [{"author": {"display_name": "A"}}]}
        paths = []
        def fetch(path):
            paths.append(path)
            return {"results": [work]} if "?" in path else work
        with patch.object(openalex, "fetch", fetch):
            self.assertEqual(json.loads(openalex.call("search_works", {"query": "a&b"}))[0]["id"], "W1")
            for wanted in ("W1", "https://doi.org/10.7717/peerj.4375", "doi:10.1000/a?x=1"):
                self.assertEqual(json.loads(openalex.call("get_work", {"id": wanted}))["abstract"], "Hello world")
            for wanted in ("", "../authors", "W1?api_key=x", "https://example.org/x"):
                with self.assertRaises(ValueError):
                    openalex.call("get_work", {"id": wanted})
        self.assertEqual(paths, ["/works?search=a%26b&per_page=10", "/works/W1", "/works/doi:10.7717/peerj.4375",
                                 "/works/doi:10.1000/a%3Fx%3D1"])

if __name__ == "__main__":
    unittest.main()
