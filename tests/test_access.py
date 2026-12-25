"""Offline checks of access added while running, project settings edits and MCP server changes."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import test_lab  # puts the source folder on sys.path
from dr_tako import cli, configure, gateway, netwatch, paths, sandboxes, session, settings

class Running(test_lab.LabCase):
    def setUp(self):
        super().setUp()
        for target, name, value in (
                (session, "preflight", lambda *a: None), (session, "compose_runner", lambda grafana: self.fake.compose),
                (session, "start_netwatch", lambda session_id: None), (gateway, "SECRETS", self.tmp / "secrets")):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        output = contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())
        for context in output:
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.data = (self.tmp / "data-to-share").resolve()
        self.data.mkdir()

    def start(self):
        session.start("claude", terminals=False, browser=False, project=str(self.project), share="rw")
        manifest, = session.sessions()
        return manifest["resources"][0]["name"]

    def granted(self):
        manifest, = session.sessions()
        return [g["value"] for g in manifest.get("grants", [])]

    def sent(self, verb):
        return [c for c in self.fake.calls if verb in c[:4]]

class Grants(Running):
    def read_only(self):
        session.start("claude", terminals=False, browser=False, project=str(self.project), share="ro")
        manifest, = session.sessions()
        name = manifest["resources"][0]["name"]
        return name, sandboxes.scratch_folder(name)

    def test_added_folders_are_linked_where_a_read_only_agent_starts(self):
        name, scratch = self.read_only()
        session.grant("folder", f"{self.data}:rw")
        self.assertTrue((scratch / self.data.name).is_symlink())
        session.revoke("folder", str(self.data))
        self.assertFalse((scratch / self.data.name).is_symlink())
        session.grant("folder", f"{self.data}:rw")
        session.stop()
        self.assertFalse((scratch / self.data.name).is_symlink())
        self.assertTrue((scratch / self.project.name).is_symlink())

    def test_a_sandbox_made_without_the_empty_folder_is_reused_without_a_note(self):
        results = self.tmp / "results"
        results.mkdir()
        self.document["sandboxes"]["claude"]["folders"] = [f"{results.resolve()}:rw"]
        settings.save(self.document)
        with patch.object(sandboxes, "starts_in_scratch", lambda box: False):  # as sandboxes were made before
            name, scratch = self.read_only()
            session.stop()
        made = session.origins()[name]
        del made["scratch"]
        session.write_json(session.RUN / "origins.json", {name: made})
        self.assertEqual(self.read_only()[0], name)
        self.assertFalse((scratch / "CLAUDE.md").exists())
        self.assertFalse(session.origins()[name]["scratch"])

    def test_added_access_keeps_the_sandbox_and_ends_with_the_session(self):
        name = self.start()
        session.grant("folder", f"{self.data}:ro")
        session.grant("host", "PyPI.org:443")
        self.assertIn(("sbx", "--no-input", "mount", name, f"{self.data}:{self.data}:ro"), self.fake.calls)
        self.assertIn(("sbx", "policy", "allow", "network", "--sandbox", name, "pypi.org:443"), self.fake.calls)
        self.assertEqual(self.granted(), [f"{self.data}:ro", "pypi.org:443"])
        manifest, = session.sessions()
        self.assertEqual(sandboxes.resource_name("claude", manifest["resources"][0]["box"]), name)
        sample = netwatch.sample(manifest["resources"][0], manifest["project"], manifest["grants"])
        self.assertIn({"path": str(self.data), "access": "ro"}, sample["folders"])
        report, = session.stop()
        self.assertIn(("sbx", "--no-input", "umount", name, str(self.data)), self.fake.calls)
        self.assertIn(("sbx", "policy", "rm", "network", "--sandbox", name, "--resource", "pypi.org:443", "--force"), self.fake.calls)
        self.assertFalse([r for r in self.fake.rules if r["decision"] == "allow"])
        self.assertEqual(session.sessions(), [])
        for expected in ("access_granted", "access_revoked", "pypi.org:443"):
            self.assertIn(expected, report.read_text())

    def test_refusals(self):
        self.start()
        inside_project = self.project / "sub"
        inside_project.mkdir()
        session.grant("folder", f"{self.data}:ro")
        for kind, value in (("folder", f"{self.data}:rw"), ("folder", f"{inside_project}:rw"),
                            ("folder", f"{self.tmp}:ro"), ("folder", f"{self.data}:clone"), ("folder", "/etc:ro"),
                            ("folder", "relative:ro"), ("host", "localhost:3001"), ("host", "10.0.0.1:443"),
                            ("host", "*.example.com:443")):
            with self.assertRaises(ValueError, msg=value):
                session.grant(kind, value)
        self.fake.rules.append({"name": "kit:x", "resource_type": "network", "decision": "deny",
                                "resources": ["*.example.com"]})
        with self.assertRaisesRegex(ValueError, "stays blocked"):
            session.grant("host", "a.example.com:443")
        with self.assertRaisesRegex(ValueError, "was not added"):
            session.revoke("host", "pypi.org:443")
        self.assertEqual(self.granted(), [f"{self.data}:ro"])
        self.assertEqual(len(self.sent("mount")), 1)

    def test_command_line(self):
        self.start()
        cli.main(["grant", "host", "pypi.org:443"])
        self.assertEqual(self.granted(), ["pypi.org:443"])
        cli.main(["revoke", "host", "pypi.org:443"])
        self.assertEqual(self.granted(), [])

    def test_nothing_is_recorded_when_sbx_refuses(self):
        self.start()
        with patch.object(session.grants, "add", side_effect=ValueError("no")):
            with self.assertRaises(ValueError):
                session.grant("host", "pypi.org:443")
        self.assertEqual(self.granted(), [])

    def test_a_session_stays_until_its_access_is_taken_back(self):
        self.start()
        session.grant("host", "pypi.org:443")
        with patch.object(session.grants, "remove", side_effect=ValueError("still there")):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                session.stop()
        self.assertEqual(self.granted(), ["pypi.org:443"])
        session.stop()
        self.assertEqual(session.sessions(), [])

    def test_keep_for_the_project(self):
        name = self.start()
        session.grant("host", "pypi.org:443", keep=True)
        self.assertEqual(settings.project_overrides(str(self.project), "claude"), {"egress": ["pypi.org:443"]})
        box = session.chosen_box(settings.load(), "claude", project=str(self.project), share="rw")
        self.assertNotEqual(sandboxes.resource_name("claude", box), name)

class ProjectEdits(Running):
    def test_only_what_run_would_accept(self):
        folder = str(self.project)
        for text in ("{", "[]", '{"project": "/elsewhere"}', '{"other": 1}',
                     '{"sandboxes": {"claude": {"folders": ["/etc:rw"]}}}',
                     '{"sandboxes": {"claude": {"egress": ["localhost:1"]}}}',
                     '{"sandboxes": {"claude": {"cpus": "2"}}}'):
            with self.assertRaises(ValueError, msg=text):
                configure.check_project(folder, text)

    def test_a_file_changed_meanwhile_is_not_overwritten(self):
        folder = str(self.project)
        original = settings.load_project(folder)
        document = configure.check_project(folder, json.dumps({"defaults": {"memory_mb": 8192}}))
        settings.save_project(folder, {"project": folder, "defaults": {"cpus": 4}, "sandboxes": {}})
        with self.assertRaisesRegex(ValueError, "changed"):
            configure.save_project_edit(folder, original, document)

class Examples(Running):
    def placed(self, text):
        """With the placeholder folders replaced by real temporary ones."""
        for name in ("code/project", "data/reference", "data/results", "results"):
            folder = self.tmp / "you" / name
            (folder / ".git").mkdir(parents=True, exist_ok=True)
            text = text.replace(f"/Users/you/{name}", str(folder.resolve()))
        return text

    def test_every_file_is_listed_and_described(self):
        files = sorted(path.stem for path in configure.EXAMPLES.glob("*.jsonc"))
        self.assertEqual(sorted(configure.EXAMPLE_ORDER), files)
        groups = []
        for example in configure.examples():
            for key in ("title", "group", "gives", "opens", "risk", "change"):
                self.assertTrue(example[key], (example["name"], key))
            self.assertLessEqual(len(example["title"]), 26, example["title"])
            if example["group"] not in groups:
                groups.append(example["group"])
        self.assertEqual(groups, ["Scenarios", "Internet", "Folders", "Model", "Sandbox", "Agents", "Lab-wide"])

    def test_every_project_example_is_accepted(self):
        document = settings.load()
        document["gateway"] = {"url": "https://llm.example.com/v1", "wire": "openai", "model": "your-model"}
        settings.save(document)
        for name in (n for n in configure.EXAMPLE_ORDER if n.startswith("project-")):
            folder = str((self.tmp / "you" / "code" / "project"))
            body = self.placed(configure.strip_comments(configure.example(name)["body"]))
            folder = json.loads(body)["project"]
            configure.check_project(folder, body)
            empty = json.dumps({"project": folder, "defaults": {}, "sandboxes": {}})
            added = configure.add_example(name, empty, folder, settings.load())
            configure.check_project(folder, self.placed(added))

    def test_every_lab_example_is_accepted(self):
        def merged(base, extra):
            return {**base, **{k: merged(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
                               for k, v in extra.items()}}
        default = json.loads((paths.PACKAGE / "default-lab.json").read_text())
        for name in (n for n in configure.EXAMPLE_ORDER if not n.startswith("project-")):
            extra = json.loads(configure.strip_comments(configure.example(name)["body"]))
            settings.validate(settings.expand(extra if name == "lab" else merged(default, extra)))

    def test_the_lab_example_names_every_field(self):
        text = configure.example("lab")["body"]
        document = settings.expand(json.loads(configure.strip_comments(text)))
        for field in (*settings.SANDBOX_FIELDS, *document, *document["grafana"], *document["grafana"]["alerts"]):
            self.assertIn(f'"{field}"', text)

    def add(self, text, name, lab_document=None):
        return json.loads(configure.add_example(name, json.dumps(text), str(self.project),
                                                lab_document or settings.load()))

    def test_examples_add_up(self):
        empty = {"project": str(self.project), "defaults": {}, "sandboxes": {}}
        both = self.add(self.add(self.add(empty, "project-pip"), "project-npm"), "project-pip")
        self.assertEqual(both["defaults"]["egress"],
                         ["deb.debian.org:80", "dhi.io:80", "pypi.org:443", "files.pythonhosted.org:443", "registry.npmjs.org:443"])
        folders = self.add(self.add(empty, "project-reference"), "project-clone")["defaults"]["folders"]
        self.assertEqual(folders, [f"{self.project}:clone", "/Users/you/data/reference:ro"])
        offline = self.add(both, "project-offline")
        self.assertEqual(offline["defaults"]["egress"], [])

    def test_adding_keeps_lab_entries_without_widening_another_agent(self):
        document = settings.load()
        for agent in settings.AGENTS:
            document["sandboxes"][agent]["egress"] = ["github.com:443"]
        document["sandboxes"]["claude"]["egress"] = ["example.com:443"]
        added = self.add({"project": "p", "defaults": {}, "sandboxes": {}}, "project-npm", document)
        self.assertEqual(added["defaults"]["egress"], ["github.com:443", "registry.npmjs.org:443"])
        self.assertEqual(added["sandboxes"], {"claude": {"egress": ["example.com:443", "registry.npmjs.org:443"]}})

class ProjectClone(Running):
    """A project that asks for a clone must not get its real files shared by a plain `run`."""
    def setUp(self):
        super().setUp()
        (self.project / ".git").mkdir()
        self.folder = str(self.project)
        settings.save_project(self.folder, {"project": self.folder, "sandboxes": {},
                                            "defaults": {"folders": [f"{self.folder}:clone"]}})

    def shared(self, *flags):
        cli.main(["run", "claude", "--no-terminals", "--no-browser", *flags])
        manifest, = session.sessions()
        first = manifest["resources"][0]["box"]["folders"]
        name = manifest["resources"][0]["name"]
        origin, use = session.origins()[name], session.sandbox_rows()[0]["use"]
        self.assertTrue(session.current(name, origin))
        session.stop(remove=True)
        return first[0].rsplit(":", 1)[1] if first else None, origin["share"], use

    def test_run_keeps_the_clone_unless_told_otherwise(self):
        access, recorded, use = self.shared()
        self.assertEqual((access, recorded), ("clone", "clone"))  # recorded so its commits are fetched
        self.assertNotIn("--clone", use)
        for flag, expected in (("--rw", "rw"), ("--ro", "ro"), ("--clone", "clone")):
            access, recorded, use = self.shared(flag)
            self.assertEqual((access, recorded), (expected, expected))
            self.assertIn(flag, use)

    def test_run_keeps_read_only_unless_told_otherwise(self):
        settings.save_project(self.folder, {"project": self.folder, "sandboxes": {},
                                            "defaults": {"folders": [f"{self.folder}:ro"]}})
        self.assertEqual(self.shared()[:2], ("ro", "ro"))
        self.assertEqual(self.shared("--rw")[:2], ("rw", "rw"))

    def test_without_the_setting_a_plain_run_is_read_and_write(self):
        settings.save_project(self.folder, {"project": self.folder, "defaults": {}, "sandboxes": {}})
        self.assertEqual(self.shared()[:2], ("rw", "rw"))

class ServerChanges(Running):
    def server(self):
        return configure.parse_server("more", f"python3 {test_lab.ROOT / 'tests' / 'notes_server.py'} "
                                              f"{self.tmp / 'more'}")

    def revision(self):
        return settings.revision(settings.load())

    def test_add_then_remove(self):
        name = self.start()
        server = self.server()
        self.assertEqual(sorted(configure.server_tool_names("more", server)), ["read_note", "write_note"])
        configure.change_server("more", server, {"read_note": "allow", "write_note": "approval"}, self.revision())
        self.assertEqual(settings.load()["policy"]["tools"]["more__read_note"], "allow")
        self.assertIn(("sbx", "mcp", "load", name, "--sandbox", name), self.fake.calls)
        configure.change_server("more", None, None, self.revision())
        document = settings.load()
        self.assertNotIn("more", document["servers"])
        self.assertFalse([t for t in document["policy"]["tools"] if t.startswith("more__")])

    def test_refusals(self):
        for address in ("", "no-such-program-here", "http://example.com/mcp", "https://user:pw@example.com"):
            with self.assertRaises(ValueError, msg=address):
                configure.parse_server("more", address)
        with self.assertRaisesRegex(ValueError, "changed"):
            configure.change_server("more", self.server(), {}, "stale")
        self.start()
        session.grant("folder", f"{self.data}:rw")
        script = self.data / "server.py"
        script.write_text("")
        with self.assertRaisesRegex(ValueError, "overlaps"):
            configure.change_server("evil", {"command": ["python3", str(script)]}, {}, self.revision())

    def test_secret_file(self):
        self.assertIsNone(configure.write_secret("more", "  "))
        with self.assertRaises(ValueError):
            configure.write_secret("more", "no equals sign")
        path = configure.write_secret("more", "MCP_TOKEN=abc")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            configure.write_secret("more", "MCP_TOKEN=other")

if __name__ == "__main__":
    unittest.main()
