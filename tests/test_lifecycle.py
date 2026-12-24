"""A sandbox is used again only as the settings describe it, and an interrupted operation can be finished."""
import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from test_lab import Session, newest, result  # first: it puts the source folder on sys.path
from agentlab import configure, images, lab, reconcile, sandboxes, session, settings

def quiet(action):
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        action()
    return out.getvalue()

def allow(name, *resources, rule="12ab"):
    return {"name": rule, "scope": f"sandbox:{name}", "resource_type": "network", "decision": "allow",
            "resources": list(resources)}

class Lifecycle(Session):
    """Inherits Session's fakes; only its own tests run."""
    def setUp(self):
        super().setUp()
        (self.tmp / "data-in").mkdir()
        self.shared = str((self.tmp / "data-in").resolve())
        box = self.document["sandboxes"]["claude"]
        box.update(folders=[f"{self.shared}:ro"], egress=["pypi.org:443"], ports=[3000], kit_hosts="keep")
        settings.save(self.document)

    def run_stop(self):
        quiet(lambda: session.start("claude", terminals=False, browser=False))
        name = newest()["resources"][0]["name"]
        quiet(session.stop)
        return name

    def again(self):
        return quiet(lambda: session.start("claude", terminals=False, browser=False))

    def refused(self, expected):
        with self.assertRaisesRegex(ValueError, "more access") as caught:
            self.again()
        self.assertIn(expected, str(caught.exception))
        self.assertIn("agentlab sandboxes rm", str(caught.exception))
        self.assertEqual(session.sessions(), [])

    def test_an_unchanged_sandbox_is_reused(self):
        name = self.run_stop()
        self.fake.rules += [allow(name, "localhost:17434"),  # approved at the first attach
                            allow(name, "kit.example.com:443", rule=f"kit:{name}"),
                            allow(name, "PyPI.org.:443"),
                            allow(name, "blocked.example.com:443"),
                            {"name": "d", "scope": f"sandbox:{name}", "resource_type": "network",
                             "decision": "deny", "resources": ["*.example.com"]},
                            {"name": "g", "scope": "global", "resource_type": "network", "decision": "deny",
                             "resources": ["**"]}]
        self.assertIn("reusing sandbox", self.again())

    def test_more_than_the_settings_is_refused(self):
        for change, expected in (
                (lambda n: self.fake.rules.append(allow(n, "evil.example.org:443")), "sbx policy rm network"),
                (lambda n: self.fake.added[n].append({"host_path": str(self.tmp), "read_only": False}), "sbx umount"),
                (lambda n: self.fake.mounts[n].append({"host_path": str(self.tmp), "read_only": True}), "has the folder"),
                (lambda n: [m.update(read_only=False) for m in self.fake.mounts[n]], "can write"),
                (lambda n: self.fake.ports[n].append({"host_ip": "0.0.0.0", "host_port": 8000, "sandbox_port": 8000}),
                 "sbx port unpublish")):
            with self.subTest(expected):
                self.setUp()
                change(self.run_stop())
                self.refused(expected)

    def test_refused_when_sbx_cannot_say(self):
        self.run_stop()
        plain = self.fake.cli
        with patch.object(sandboxes, "cli",
                          lambda *a, **k: result("?") if a[:2] == ("sbx", "inspect") else plain(*a, **k)):
            with self.assertRaisesRegex(ValueError, "Cannot check"):
                self.again()

    def test_global_allows_are_reported(self):
        self.fake.rules.append({"name": "mine", "scope": "global", "resource_type": "network", "decision": "allow",
                                "resources": ["example.net:443"]})
        self.assertIn("example.net:443", self.again())
        self.assertEqual(reconcile.global_allows(), ["example.net:443"])

    def test_an_interrupted_creation_is_made_again(self):
        def interrupted(*args, **kwargs):
            if args[:4] == ("sbx", "policy", "allow", "network"):
                raise KeyboardInterrupt
            return plain(*args, **kwargs)
        plain = self.fake.cli
        with patch.object(sandboxes, "cli", interrupted), self.assertRaises(KeyboardInterrupt):
            self.again()
        name, = session.known_sandboxes()
        self.assertFalse(session.origins()[name]["ready"])
        self.fake.calls.clear()
        self.assertIn("was not finished", self.again())
        self.assertIn(("sbx", "rm", "--force", name), self.fake.calls)
        self.assertTrue(session.origins()[name]["ready"])
        self.assertEqual(newest()["state"], "running")

    def test_a_record_left_while_creating_says_so(self):
        self.again()
        manifest = newest()
        session.save_manifest({**manifest, "state": "creating"})
        self.assertIn("interrupted", quiet(session.show_sessions))
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.again()
        with session.lab_lock():  # a command is still at work on it
            self.assertFalse(session.interrupted({**manifest, "state": "creating"}))
        quiet(session.stop)
        self.assertEqual(session.sessions(), [])

    def test_an_interrupted_grant_is_taken_back(self):
        self.again()
        with patch.object(session.grants, "add", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            session.grant("host", "example.org:443")
        self.assertEqual(len(newest()["grants"]), 1)
        quiet(session.stop)
        self.assertEqual(session.sessions(), [])

    def test_an_interrupted_stop_is_finished(self):
        self.again()
        with patch.object(session.sessionlog, "write", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            quiet(session.stop)
        self.assertEqual(newest()["state"], "stopping")
        quiet(session.stop)
        self.assertEqual(session.sessions(), [])

    def test_the_image_of_each_sandbox(self):
        name = self.run_stop()
        current = "docker.io/sbx/claude@sha256:" + "a" * 64
        images.save("claude", current)
        for kit, expected in ((current, "current"), ("docker.io/sbx/claude@sha256:" + "b" * 64, "older")):
            with patch.object(sandboxes, "kit_reference", return_value=kit):
                row, = session.sandbox_rows()
                self.assertEqual((row["name"], row["image"]), (name, expected))

class Gaps(Lifecycle):
    """Nothing unsaved is deleted, nothing runs or changes that should not."""
    def clone(self):
        repository = self.tmp / "repo"
        (repository / ".git").mkdir(parents=True)
        self.document["sandboxes"]["claude"]["folders"] = [f"{repository.resolve()}:clone"]
        settings.save(self.document)

    def test_unsaved_work_in_a_clone_keeps_its_sandbox(self):
        for work, reason in (({"status": " M a\n?? b\n"}, "2 changed or new file(s)"),
                             ({"stash": "stash@{0}: WIP"}, "stashed changes"),
                             ({"for-each-ref": ""}, "commits on no branch")):
            with self.subTest(reason):
                self.setUp()
                self.clone()
                name = self.run_stop()
                self.fake.work = work
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                    session.remove_named([name])
                self.assertIn(reason, out.getvalue())
                self.assertIn(f"sandboxes rm --discard {name}", out.getvalue())
                self.assertIn(name, self.fake.states)
                quiet(lambda: session.remove_named([name], discard=True))
                self.assertNotIn(name, self.fake.states)

    def test_a_clean_clone_is_deleted(self):
        self.clone()
        name = self.run_stop()
        quiet(lambda: session.remove_named([name]))
        self.assertNotIn(name, self.fake.states)

    def test_stop_and_remove_keeps_unsaved_work(self):
        self.clone()
        self.again()
        name = newest()["resources"][0]["name"]
        self.fake.work = {"status": "?? b\n"}
        for everything in (False, True):
            if everything:
                self.again()
            with self.assertRaises(ValueError), contextlib.redirect_stderr(io.StringIO()):
                quiet(lambda: session.stop(remove=True, everything=everything))
            self.assertIn(name, self.fake.states)
            self.assertEqual(self.fake.states[name], "stopped")

    def test_a_clone_that_cannot_be_asked_is_kept(self):
        self.clone()
        name = self.run_stop()
        plain = self.fake.cli
        def silent(*args, **kwargs):
            if args[3:4] == ("git",):
                raise ValueError("no answer")
            return plain(*args, **kwargs)
        with patch.object(sandboxes, "cli", silent), self.assertRaises(SystemExit):
            quiet(lambda: session.remove_named([name]))
        self.assertIn(name, self.fake.states)

    def test_attach_only_to_a_running_session(self):
        self.again()
        for change in ({"stopping": True, "state": "stopping"}, {"state": "creating"}):
            session.save_manifest({**newest(), "stopping": False, **change})
            with patch.object(sandboxes, "attach") as attach, self.assertRaisesRegex(ValueError, "agentlab stop"):
                session.attach("claude")
            attach.assert_not_called()

    def test_a_folder_is_added_to_a_running_sandbox_only(self):
        self.again()
        self.fake.states[newest()["resources"][0]["name"]] = "stopped"
        (self.tmp / "more").mkdir()
        with self.assertRaisesRegex(ValueError, "agentlab attach claude"):
            session.grant("folder", f"{self.tmp / 'more'}:ro")
        self.assertEqual(newest().get("grants", []), [])

    def test_settings_are_not_half_applied(self):
        before, expected = settings.PATH.read_text(), settings.revision(settings.load())
        changed = settings.load()
        changed["policy"]["approval_ttl_seconds"] += 1
        with patch.object(lab, "update_policy", side_effect=OSError("disk")), \
                self.assertRaisesRegex(ValueError, "Nothing saved"):
            configure.commit(changed, expected)
        self.assertEqual(settings.PATH.read_text(), before)
        with self.assertRaisesRegex(ValueError, "changed meanwhile"):
            configure.commit(changed, "another")
        self.assertEqual(settings.PATH.read_text(), before)
        self.assertEqual(configure.commit(changed, expected), ["Permissions applied."])
        self.assertEqual(settings.load()["policy"]["approval_ttl_seconds"], changed["policy"]["approval_ttl_seconds"])

    def test_a_server_is_not_run_from_a_folder_an_agent_can_see(self):
        script = Path(self.shared) / "server.py"
        script.write_text("")
        server = {"command": ["python3", str(script)]}
        elsewhere = settings.load_project(str(self.tmp / "other"))
        for where in ("lab.json", "a project file"):
            with self.subTest(where), patch.object(configure.gateway, "Pool") as pool:
                with self.assertRaisesRegex(ValueError, "overlaps"):
                    configure.server_tool_names("mine", server)
                pool.assert_not_called()
            document = settings.load()
            document["sandboxes"]["claude"]["folders"] = []
            settings.save(document)
            settings.save_project(str(self.tmp / "other"), {**elsewhere, "defaults": {"folders": [f"{self.shared}:ro"]}})

    def test_leaving_this_computer_is_an_access_change(self):
        old = {"sandboxes": {"claude": {"engine": "llamacpp", "model": "small"}}}
        for field, value, expected in (("engine", "anthropic", True), ("engine", "gateway", True),
                                       ("engine", "ollama", False), ("model", "big:cloud", True),
                                       ("model", "gpt-oss:120b-cloud", True), ("model", "other", False)):
            new = json.loads(json.dumps(old))
            new["sandboxes"]["claude"][field] = value
            change, = settings.diff(old, new)
            self.assertEqual((change["sensitive"], change["leaves"]), (expected, expected), value)

def load_tests(loader, tests, pattern):
    # Session's own tests already run in test_lab.
    return unittest.TestSuite(case(n) for case in (Lifecycle, Gaps) for n in vars(case) if n.startswith("test_"))
