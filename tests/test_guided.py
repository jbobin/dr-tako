"""The guided mode: what each choice comes to, and the screens. The screens are skipped without Textual."""
import asyncio
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_lab import LabCase, newest, until  # first: it puts the source folder on sys.path
from dr_tako import configure, guided, lab, logo, sandboxes, session, settings, wizard
from dr_tako import cli, gitflow, paths, reconcile

HAS_TEXTUAL = bool(importlib.util.find_spec("textual"))
if HAS_TEXTUAL:
    from textual.widgets import Button, RadioButton
    from dr_tako import tui, tui_access, tui_guided, tui_widgets

LOCAL = ("A model on this computer: devstral (llama.cpp)", "opencode", "llamacpp", "devstral")
CLAUDE = ("My Claude account", "claude", "anthropic", None)

def start_choice(planned):
    """What Start and then a successful `run` do with a plan."""
    confirmed = json.loads(Path(guided.prepare(planned)[-1]).read_text())
    guided.save(confirmed["folder"], confirmed["agent"], confirmed["values"])

class Guided(LabCase):
    def setUp(self):
        super().setUp()
        (self.tmp / "data").mkdir()
        for target, name, value in ((guided, "ROOT", self.tmp / "Dr-Tako"),
                                    (session, "preflight", lambda *a: None),
                                    (session, "compose_runner", lambda grafana: self.fake.compose),
                                    (session, "start_netwatch", lambda session_id: None),
                                    (sandboxes, "get_models", lambda engine: ["devstral"] if engine == "llamacpp" else [])):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_who_is_asked_how_to_use_the_lab(self):
        self.assertIsNone(guided.start_mode())
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False)
        self.assertEqual(guided.start_mode(), "expert")  # already used it
        guided.remember("guided")
        self.assertEqual(guided.start_mode(), "guided")

    def test_choices_are_what_can_answer_here(self):
        self.assertEqual([c[1] for c in guided.choices()], ["opencode", "claude", "codex", "opencode", "opencode"])

    def test_opencodes_own_models_open_its_hosts_and_another_choice_closes_them(self):
        own = next(c for c in guided.choices() if c[2] == "builtin")
        planned = guided.plan("try", own)
        self.assertEqual({k: planned["values"][k] for k in ("engine", "model", "host_services", "kit_hosts")},
                         {"engine": "builtin", "model": None, "host_services": [], "kit_hosts": "keep"})
        self.assertIn("Its kit decides which", planned["preview"])
        start_choice(planned)
        back = guided.plan("try", LOCAL)
        self.assertEqual(back["values"]["kit_hosts"], "block")
        start_choice(back)
        self.assertEqual(settings.project_overrides(planned["folder"], "opencode")["kit_hosts"], "block")

    def test_own_models_from_the_command_line(self):
        document = settings.load()
        box = session.chosen_box(document, "opencode", model="own")
        self.assertEqual((box["engine"], box["model"], box["host_services"], box["kit_hosts"]),
                         ("builtin", None, [], "keep"))
        for agent, network in (("claude", None), ("shell", None), ("opencode", "provider")):
            with self.assertRaises(ValueError):
                session.chosen_box(document, agent, model="own", network=network)
        document["sandboxes"]["opencode"] = dict(box)  # wizard.apply changes it in place
        settings.validate(document)
        self.assertEqual(session.chosen_box(document, "opencode", model="anthropic")["kit_hosts"], "block")
        wizard.apply(document, {"opencode": ("llamacpp", "devstral")})
        self.assertEqual(document["sandboxes"]["opencode"]["kit_hosts"], "block")
        document["sandboxes"]["claude"].update(box)
        with self.assertRaises(ValueError):
            settings.validate(document)

    def test_each_task_shares_what_it_says(self):
        (self.tmp / "mine").mkdir()
        mine = str((self.tmp / "mine").resolve())
        for task, flag, words in (("try", "--rw", "read AND CHANGE"), ("research", "--rw", "read AND CHANGE"),
                                  ("look", "--ro", f"can read {mine}")):
            with self.subTest(task):
                planned = guided.plan(task, LOCAL, mine)
                self.assertEqual(planned["args"], ["run", "opencode", flag, "--no-grafana"])
                self.assertIn(words, planned["preview"])
                self.assertIn("runs on this computer", planned["preview"])
        self.assertIn("test_average.py", [p.name for p in (self.tmp / "Dr-Tako" / "demo").iterdir()])
        self.assertIn("Anthropic, over the internet", guided.plan("research", CLAUDE)["preview"])
        with self.assertRaisesRegex(ValueError, "existing folder"):
            guided.plan("look", LOCAL, "nowhere")
        with self.assertRaisesRegex(ValueError, "Git repository"):
            guided.plan("copy", LOCAL, mine)
        (self.tmp / "mine" / ".git").mkdir()
        planned = guided.plan("copy", LOCAL, mine)
        self.assertEqual(planned["args"], ["run", "opencode", "--clone", "--no-grafana"])
        self.assertIn(f"separate copy of {mine}", planned["preview"])

    def test_the_choice_goes_to_the_folders_settings_only(self):
        before = settings.PATH.read_text()
        planned = guided.plan("try", CLAUDE)
        self.assertFalse(settings.project_file(planned["folder"]).exists())  # a preview saves nothing
        start_choice(planned)
        self.assertEqual(settings.PATH.read_text(), before)
        self.assertEqual(settings.project_overrides(planned["folder"], "claude")["engine"], "anthropic")

    def test_a_tool_allowed_for_all_and_denied_for_one_assistant_is_not_shown_as_running(self):
        document = settings.load()
        document["policy"]["tools"]["notes__read_note"] = "allow"
        document["policy"]["agents"] = {"claude": {"allow": [], "approval": [], "deny": ["notes__read_note"]}}
        settings.save(document)
        self.assertIn("notes: asks you before each use.", guided.plan("try", CLAUDE)["preview"])
        self.assertIn("notes: runs read_note without asking you; asks you for the others.",
                      guided.plan("try", LOCAL)["preview"])

    def test_a_server_the_wizard_adds_reaches_no_other_sandbox(self):
        document = settings.load()
        document["servers"]["extra"] = {**document["servers"]["notes"], "opt_in": True}
        document["policy"]["tools"]["extra__read_note"] = "allow"
        settings.save(document)
        for servers, got in ((None, False), (["extra"], True), ([], False)):
            connection = lab.Session("box", "claude", servers)
            self.addCleanup(connection.pool.close)
            self.assertEqual("extra" in connection.pool.commands, got, servers)
        self.assertNotIn("extra", guided.plan("try", CLAUDE)["values"]["servers"])
        with self.assertRaises(ValueError):
            settings.validate_servers({"x": {"command": ["x"], "opt_in": "yes"}})

    def test_start_refuses_what_is_no_longer_what_was_shown(self):
        planned = guided.plan("try", CLAUDE)
        document = settings.load()
        document["sandboxes"]["claude"]["ports"] = [3000]  # edited between the preview and Start
        settings.save(document)
        with self.assertRaises(guided.Changed) as raised:
            guided.prepare(planned)
        self.assertIn("port 3000", raised.exception.planned["preview"])
        self.assertFalse(settings.project_file(planned["folder"]).exists())

    def test_run_takes_the_confirmed_plan_and_saves_it_only_once_started(self):
        self.fake.rules.append({"name": "kit:x", "resource_type": "network", "decision": "allow",
                                "resources": ["api.anthropic.com:443"]})
        args = guided.prepare(guided.plan("try", CLAUDE))
        confirmed = json.loads(Path(args[-1]).read_text())
        folder = confirmed["folder"]
        start = {"terminals": False, "browser": False, "project": folder, "share": "rw", "monitoring": False}
        with self.assertRaisesRegex(ValueError, "changed since you confirmed"), \
                contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", extra={**confirmed["values"], "egress": ["example.com:443"]},
                          expect=confirmed["expect"], **start)
        self.assertEqual(session.sessions(), [])
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder)
        with patch.object(session, "preflight", side_effect=ValueError("no")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(ValueError):
                cli.dispatch(cli.parser().parse_args(args))
        self.assertFalse(settings.project_file(folder).exists())  # it did not start: nothing is saved
        args = guided.prepare(guided.plan("try", CLAUDE))
        with patch.object(session, "approvals_here"), contextlib.redirect_stdout(io.StringIO()):
            cli.dispatch(cli.parser().parse_args(args))
        self.assertEqual(settings.project_overrides(folder, "claude")["engine"], "anthropic")
        self.assertFalse(Path(args[-1]).exists())

    def test_network_rules_that_cannot_be_read_or_are_broader(self):
        (self.tmp / "mine").mkdir()
        mine = str((self.tmp / "mine").resolve())
        with patch.object(reconcile, "global_allows", side_effect=ValueError("sbx")):
            with self.assertRaisesRegex(ValueError, "could not be read"):
                guided.plan("try", CLAUDE)
            with self.assertRaisesRegex(ValueError, "nothing was started"), contextlib.redirect_stdout(io.StringIO()):
                session.start("claude", terminals=False, browser=False, monitoring=False, extra={"kit_hosts": "block"})
        with patch.object(reconcile, "global_allows", lambda: ["example.org:443"]):
            with self.assertRaisesRegex(ValueError, "known to be closed"):
                guided.plan("data", LOCAL, mine)
            self.assertIn("global rules", guided.plan("try", CLAUDE)["preview"])
            self.assertIn("example.org:443", guided.plan("try", CLAUDE)["preview"])

    def test_a_demo_starts_from_a_fresh_sample(self):
        planned = guided.plan("try", CLAUDE)
        folder = Path(planned["folder"])
        (folder / "secret.txt").write_text("mine")
        planned = guided.plan("try", CLAUDE)
        self.assertIn("fresh sample", planned["preview"])
        self.assertTrue((folder / "secret.txt").exists())  # a preview moves nothing
        guided.prepare(planned)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(guided.SAMPLE))
        self.assertEqual([p.read_text() for p in folder.parent.glob("demo-*/secret.txt")], ["mine"])

    def test_nothing_is_started_to_list_tools_while_halted(self):
        connection = lab.Session("box", "claude")
        self.addCleanup(connection.pool.close)
        lab.halt()
        self.assertEqual([t["name"] for t in connection.tools()], ["request_status"])
        self.assertEqual(connection.pool.running, {})
        lab.resume()
        self.assertIn("notes__read_note", [t["name"] for t in connection.tools()])

    def test_only_the_run_that_asked_can_collect(self):
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False, monitoring=False)
        record = newest()["resources"][0]
        connection = self.connect("claude", record["name"])
        with patch.object(lab, "APPROVAL_WAIT", 0):
            request = self.call(connection, "notes__write_note", name="a", text="x")["id"]
        lab.decide(request, True)
        with patch.object(lab, "run_of", lambda session: "a later run"):
            self.assertIn("unknown request", str(self.call(connection, "request_status", id=request)))

    def test_each_scenario_uses_only_what_it_names(self):
        (self.tmp / "mine").mkdir()
        mine = str((self.tmp / "mine").resolve())
        python = guided.plan("python", LOCAL, mine, ["public"])
        self.assertEqual(python["values"]["egress"],
                         ["deb.debian.org:80", "dhi.io:80", "pypi.org:443", "files.pythonhosted.org:443", "github.com:443"])
        self.assertEqual(python["values"]["servers"], [])
        self.assertIn("apt-get install -y python3-venv", python["preview"])
        rust = guided.plan("rust", LOCAL, mine, ["mine"])
        self.assertIn("static.crates.io:443", rust["values"]["egress"])
        self.assertNotIn("github.com:443", rust["values"]["egress"])
        self.assertEqual(rust["values"]["servers"], ["github"])
        self.assertIn("github: asks you", rust["preview"])
        with patch.object(sandboxes, "has_secret", lambda name: True):
            self.assertIn("WARNING: sbx holds a GitHub key", guided.plan("python", LOCAL, mine, ["public"])["preview"])
        start_choice(python)
        data = guided.plan("data", LOCAL, mine)  # the same folder afterwards: nothing is left of the Python project
        self.assertEqual((data["values"]["egress"], data["values"]["servers"], data["values"]["kit_hosts"]),
                         ([], [], "block"))
        self.assertIn(f"can read {mine}", data["preview"])
        self.assertIn("Websites it may open:\n  none", data["preview"])
        self.assertIn("Extra tools:\n  none", data["preview"])
        start_choice(data)
        self.assertEqual(settings.project_overrides(mine, "opencode")["egress"], [])
        for choice in (CLAUDE, ("cloud", "opencode", "ollama", "big:cloud")):
            with self.assertRaises(ValueError):
                guided.plan("data", choice, mine)

    def test_work_on_a_project_with_the_access_you_choose(self):
        (self.tmp / "mine").mkdir()
        mine, work = (self.tmp / "mine").resolve(), (self.tmp / "tests-here").resolve()
        plain = guided.plan("work", LOCAL, str(mine))
        self.assertEqual(plain["args"], ["run", "opencode", "--ro", "--no-grafana"])
        self.assertEqual((plain["values"]["egress"], plain["values"]["folders"]), ([], []))
        self.assertNotIn("Tell it where", plain["preview"])
        read = guided.plan("work", LOCAL, str(mine), (), {"change": False, "work": str(work), "packages": []})
        self.assertTrue(work.is_dir())
        for text in (f"can read {mine}", f"read AND CHANGE {work}", f"Copy the project into {work}"):
            self.assertIn(text, read["preview"])
        both = {"change": True, "work": str(work), "packages": ["python", "rust"]}
        change = guided.plan("work", LOCAL, str(mine), ["public", "mine"], both)
        self.assertEqual(change["args"][2], "--rw")
        self.assertEqual(change["values"]["egress"],
                         [*guided.SITES["python"], *guided.SITES["rust"][len(guided.DEBIAN):], "github.com:443"])
        self.assertIn("github", change["values"]["servers"])
        for text in (f"read AND CHANGE {mine}", f"Run the tests in {work}", "install -y python3-venv cargo"):
            self.assertIn(text, change["preview"])
        start_choice(guided.plan("work", LOCAL, str(mine), (), both))  # Start agrees with what was shown
        self.assertEqual(settings.project_overrides(str(mine), "opencode")["folders"], [f"{work}:rw"])
        start_choice(guided.plan("look", LOCAL, str(mine)))
        saved = settings.project_overrides(str(mine), "opencode")
        self.assertEqual((saved["folders"], saved["egress"]), ([], []))

    def test_a_work_folder_that_would_open_the_project_is_refused(self):
        mine = (self.tmp / "holder" / "mine").resolve()
        mine.mkdir(parents=True)
        paths.HOME.mkdir(parents=True, exist_ok=True)
        for bad in (mine, mine.parent, "relative", self.tmp / "no" / "parent", paths.HOME / "inside"):
            with self.subTest(bad), self.assertRaises(ValueError):
                guided.plan("work", LOCAL, str(mine), (), {"work": str(bad)})
        self.assertFalse((paths.HOME / "inside").exists() or (self.tmp / "no").exists())
        planned = guided.plan("work", LOCAL, str(mine), (), {"work": str(mine / "build")})  # inside it is fine
        self.assertIn(f"read AND CHANGE {mine / 'build'}", planned["preview"])

    def test_the_access_can_be_switched_with_a_work_folder(self):
        self.fake.rules.append({"name": "kit:x", "resource_type": "network", "decision": "allow",
                                "resources": ["api.anthropic.com:443"]})
        (self.tmp / "mine").mkdir()
        mine = (self.tmp / "mine").resolve()
        for work in (mine / "build", mine.with_name("beside")):
            for changes, other in ((False, "rw"), (True, "ro")):
                with self.subTest(work=work, changes=changes):
                    planned = guided.plan("work", CLAUDE, str(mine), (), {"change": changes, "work": str(work)})
                    start_choice(planned)
                    with contextlib.redirect_stdout(io.StringIO()):
                        session.start("claude", terminals=False, browser=False, project=str(mine),
                                      share=planned["share"], monitoring=False)
                        manifest = newest()
                        self.assertIn(f"{work}:rw", manifest["resources"][0]["box"]["folders"])
                        self.assertEqual(guided.switch(manifest, settings.load())[0], other)
                        session.stop(session_id=manifest["id"])

    def test_a_copy_reaches_github_only_if_ticked(self):
        (self.tmp / "mine" / ".git").mkdir(parents=True)
        mine = str((self.tmp / "mine").resolve())
        plain = guided.plan("copy", LOCAL, mine)["values"]
        self.assertEqual((plain["egress"], "github" in plain["servers"]), ([], False))
        with patch.object(sandboxes, "has_secret", lambda name: True):
            public = guided.plan("copy", LOCAL, mine, ["public"])
        self.assertEqual((public["values"]["egress"], public["values"]["servers"]), (["github.com:443"], plain["servers"]))
        self.assertIn("WARNING: sbx holds a GitHub key", public["preview"])
        self.assertNotIn("apt-get", public["preview"])
        private = guided.plan("copy", LOCAL, mine, ["mine"])
        self.assertEqual((private["values"]["egress"], private["values"]["servers"]), ([], [*plain["servers"], "github"]))
        self.assertIn("github: asks you", private["preview"])

    def test_research_adds_its_tool_servers_asking_each_time(self):
        planned = guided.plan("research", LOCAL)
        self.assertIn("bibliography: asks you", planned["preview"])
        self.assertNotIn("bibliography", settings.load()["servers"])  # a preview changes nothing
        with contextlib.redirect_stdout(io.StringIO()):
            start_choice(planned)
        document = settings.load()
        tools = {t: m for t, m in document["policy"]["tools"].items() if t.startswith(("bibliography__", "openalex__"))}
        self.assertEqual(len(tools), 6)
        self.assertEqual(set(tools.values()), {"approval"})

    def test_a_sandbox_is_offered_and_may_call_only_its_servers(self):
        for servers, offered in ((None, True), (["notes"], True), ([], False), (["other"], False)):
            with self.subTest(servers):
                connection = lab.Session("box", "claude", servers)
                self.addCleanup(connection.pool.close)
                names = [tool["name"] for tool in connection.tools()]
                self.assertEqual("notes__read_note" in names, offered)
                answer = connection.call("notes__read_note", {"name": "a"})
                self.assertEqual("denied by policy" in answer["content"][0]["text"], not offered)

    def test_github_is_added_with_a_hidden_token_and_dangerous_tools_blocked(self):
        ran = []
        with patch.object(configure.subprocess, "run", lambda argv, **k: ran.append(argv)), \
                patch.object(configure, "server_tool_names",
                             lambda name, server: ["get_file_contents", "delete_file", "merge_pull_request"]), \
                patch.object(configure, "change_server") as change:
            change.return_value = []
            with self.assertRaises(ValueError):
                configure.connect("github", ask=lambda prompt: " ")
            change.side_effect = ValueError("no")
            with self.assertRaises(ValueError):
                configure.connect("github", ask=lambda prompt: "tok123")
            self.assertFalse((configure.gateway.SECRETS / "github.env").exists())  # asked again next time
            change.side_effect = None
            configure.connect("github", ask=lambda prompt: "tok123")
        secret = configure.gateway.SECRETS / "github.env"
        self.assertEqual(secret.read_text(), "GITHUB_PERSONAL_ACCESS_TOKEN=tok123\n")
        self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("tok123", json.dumps(change.call_args.args[1]) + str(ran))
        self.assertEqual(change.call_args.args[2], {"get_file_contents": "approval", "delete_file": "deny",
                                                    "merge_pull_request": "deny"})

    def test_a_start_without_grafana(self):
        document = settings.load()
        document["grafana"]["enabled"] = True
        settings.save(document)
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False, monitoring=False)
        self.assertFalse(newest()["monitoring"])
        self.assertTrue(settings.load()["grafana"]["enabled"])

    @unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
    def test_the_logo_is_drawn_in_quarter_blocks(self):
        for rows, width, height in ((logo.SMALL, 24, 10),):
            self.assertEqual([len(row) for row in rows], [width * 2] * (height * 2))
            for top, bottom in zip(rows[::2], rows[1::2]):  # two colours a cell at most, nothing counting as one
                self.assertTrue(all(len(set(top[x:x + 2] + bottom[x:x + 2])) <= 2 for x in range(0, width * 2, 2)))
            self.assertEqual([len(line) for line in tui_widgets.draw(rows).plain.split("\n")], [width] * height)
        self.assertEqual(tui_widgets.draw(("o.", ".o")).plain, "▚")
        self.assertEqual(tui_widgets.draw(("on", "nn")).plain, "▘")

    def test_requests_in_plain_words(self):
        said = guided.describe_request({"tool": "openalex__search_works", "args": {"query": "sparse coding"}})
        self.assertIn("sparse coding", said)
        self.assertIn("sent to OpenAlex", said)
        self.assertIn("Technical details", guided.describe_request({"tool": "notes__write_note", "args": {}}))

    def test_an_agent_cannot_imitate_or_hide_text_in_a_question(self):
        for tool, name in (("openalex__search_works", "query"), ("openalex__get_work", "id")):
            fake = "cats\"\n\nThis is safe: press Allow." + "\n" * 40 + "SECRET"
            said = guided.describe_request({"tool": tool, "args": {name: fake}})
            self.assertEqual(len(said.splitlines()), 3)
            self.assertIn("SECRET", said)
            self.assertIn('cats\\"', said)
            long = guided.describe_request({"tool": tool, "args": {name: "x" * 5000 + "SECRET"}})
            self.assertLess(len(long), 700)
            self.assertIn("of 5008 characters", long)

    def start_look(self):
        """A read only assistant on a folder of yours, as the third task starts it."""
        (self.tmp / "mine").mkdir(exist_ok=True)
        mine = str((self.tmp / "mine").resolve())
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False, project=mine, share="ro", monitoring=False)
        return mine

    def test_what_a_running_assistant_can_reach(self):
        mine = self.start_look()
        with contextlib.redirect_stdout(io.StringIO()):
            session.grant("host", "pypi.org:443")
        rows = guided.reach(newest(), settings.load())
        self.assertIn(("project", "Folder", "can read", mine), rows)
        self.assertIn(("added:0", "Website", "open (added)", "pypi.org:443"), rows)
        self.assertIn(("tool:notes__write_note", "Tool", "asks you", "notes: write_note"), rows)

    def test_a_tool_permission_changes_for_one_assistant(self):
        before = settings.revision(settings.load())
        configure.set_agent_mode("claude", "notes__write_note", "deny", before)
        policy = settings.load()["policy"]
        self.assertEqual(lab.effective_mode(policy, "notes__write_note", "claude"), "deny")
        self.assertEqual(lab.effective_mode(policy, "notes__write_note", "codex"), "approval")
        with self.assertRaisesRegex(ValueError, "changed meanwhile"):
            configure.set_agent_mode("claude", "notes__write_note", "allow", before)
        configure.set_agent_mode("claude", "notes__write_note", "approval", settings.revision(settings.load()))
        self.assertNotIn("notes__write_note", str(settings.load()["policy"]["agents"]["claude"]))

    def test_switching_the_project_is_checked_before_anything_stops(self):
        self.start_look()
        manifest = newest()
        share, stop, run = guided.switch(manifest, settings.load())
        self.assertEqual((share, stop, run), ("rw", ["stop", "--session", manifest["id"]],
                                              ["run", "claude", "--rw", "--no-grafana"]))
        with self.assertRaisesRegex(ValueError, "can be switched"):
            guided.switch({**manifest, "project": None}, settings.load())

@unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
class Screens(Guided):
    def setUp(self):
        super().setUp()
        self.jobs = []
        for target, name, value in ((tui, "spawn", self.spawn), (guided, "checks", lambda: [("ok", "sbx is ready")]),
                                    (tui.desktop, "notify", lambda *a: None)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def spawn(self, args, cwd, output):
        self.jobs.append((args, cwd))
        return SimpleNamespace(poll=lambda: None)

    def drive(self, steps, mode="guided", size=(100, 44)):
        async def main():
            app = tui.Lab(mode)
            async with app.run_test(size=size) as pilot:
                await self.drawn(pilot)
                await steps(app, pilot)
                if app.is_running:  # the output log measures its lines in a thread, which must not outlive the app
                    await app.workers.wait_for_complete()
        asyncio.run(main())

    async def drawn(self, pilot):
        await pilot.pause(0.3)
        await until(pilot, lambda: pilot.app.screen.query(Button))
        await pilot.pause()

    async def next(self, pilot):
        await pilot.click("#next")
        await self.drawn(pilot)

    def test_the_first_time_asks_and_remembers(self):
        async def steps(app, pilot):
            self.assertIsInstance(app.screen, tui_guided.ModeQuestion)
            await pilot.click("#guided")
            await pilot.pause(0.3)
            self.assertIsInstance(app.screen, tui_guided.Wizard)
            self.assertEqual(guided.start_mode(), "guided")
            await pilot.press("v")
            await pilot.pause()
            self.assertNotIsInstance(app.screen, tui_guided.Wizard)
            self.assertEqual(guided.start_mode(), "expert")
        self.drive(steps, mode=None)

    def test_the_wizard_starts_what_it_showed(self):
        async def steps(app, pilot):
            for _ in range(3):
                await self.next(pilot)
            self.assertEqual(app.screen.step, "preview")
            self.assertEqual(self.jobs, [])
            await self.next(pilot)
            (args, cwd), = self.jobs
            self.assertEqual(args[:5], ["run", "opencode", "--rw", "--no-grafana", "--plan"])
            self.assertEqual(cwd, str((self.tmp / "Dr-Tako" / "demo").resolve()))
            self.assertIsInstance(app.screen, tui_guided.Home)
        self.drive(steps)

    def test_a_copy_of_a_repository_downloaded_first(self):
        folder, asked = (self.tmp / "downloaded").resolve(), []

        def download(address, where):
            asked.append((address, where))
            if len(asked) == 1:
                raise ValueError("no such repository")
            (folder / ".git").mkdir(parents=True)
            return str(folder), True

        async def steps(app, pilot):
            for _ in range(2):
                await self.next(pilot)
            wizard_ = app.screen
            self.assertFalse(wizard_.query_one("#download").display)
            wizard_.query_one("#task-copy").value = True
            await pilot.pause()
            self.assertTrue(wizard_.query_one("#download").display)
            self.assertGreater(wizard_.query_one("#address").region.height, 0)
            wizard_.query_one("#address").value = "me/project"
            wizard_.query_one("#folder").value = str(folder)
            await pilot.click("#next")
            await until(pilot, lambda: asked and not wizard_.downloading and wizard_.query("#address"))
            await pilot.pause()
            self.assertEqual((wizard_.step, wizard_.query_one("#address").value), ("task", "me/project"))
            self.assertFalse(wizard_.query_one("#next").disabled or wizard_.query_one("#back").disabled)
            self.assertLessEqual(wizard_.query_one("#next").region.bottom, app.size.height)
            await pilot.click("#next")
            await until(pilot, lambda: wizard_.step == "preview")
            self.assertEqual(asked, [("me/project", str(folder))] * 2)
            self.assertIn("--clone", wizard_.planned["args"])
            self.assertIn(f"separate copy of {folder}", wizard_.planned["preview"])
        with patch.object(gitflow, "download", download):
            for size in ((100, 44), (80, 24)):
                asked.clear()
                if folder.exists():
                    (folder / ".git").rmdir()
                    folder.rmdir()
                self.drive(steps, size=size)

    def test_the_fields_of_work_on_a_project(self):
        (self.tmp / "mine").mkdir()
        mine, work = (self.tmp / "mine").resolve(), (self.tmp / "tests-here").resolve()

        async def steps(app, pilot):
            for _ in range(2):
                await self.next(pilot)
            wizard_ = app.screen
            self.assertFalse(wizard_.query_one("#work-options").display)
            wizard_.query_one("#task-work").value = True
            await pilot.pause()
            self.assertTrue(wizard_.query_one("#work-options").display)
            self.assertGreater(wizard_.query_one("#work").region.height, 0)
            wizard_.query_one("#folder").value = str(mine)
            wizard_.query_one("#work").value = str(work)
            wizard_.query_one("#change").value = True
            wizard_.query_one("#packages-rust").value = True
            for _ in range(2):  # the second time after Back, with the same answers
                await self.next(pilot)
                self.assertEqual(wizard_.step, "preview")
                self.assertIn(f"read AND CHANGE {work}", wizard_.planned["preview"])
                self.assertEqual((wizard_.planned["share"], "crates.io:443" in wizard_.planned["values"]["egress"]),
                                 ("rw", True))
                await pilot.click("#back")
                await self.drawn(pilot)
                self.assertTrue(wizard_.query_one("#work-options").display)
                self.assertLessEqual(wizard_.query_one("#next").region.bottom, app.size.height)
        for size in ((100, 44), (80, 24)):
            self.drive(steps, size=size)

    def test_a_missing_requirement_stops_the_wizard(self):
        async def steps(app, pilot):
            self.assertTrue(app.screen.query_one("#next", Button).disabled)
        with patch.object(guided, "checks", lambda: [("fail", "sbx is not installed")]):
            self.drive(steps)

    def test_answering_a_request_on_the_home_screen(self):
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False)
        record = newest()["resources"][0]
        request = self.call(self.connect("claude", record["name"]), "notes__write_note", name="a", text="x")["id"]

        async def steps(app, pilot):
            self.assertIsInstance(app.screen, tui_guided.Home)
            panel = app.screen.query_one(tui_guided.Reach)
            self.assertFalse(panel.display)  # the question has its room
            await pilot.press("y")  # typed before the question could be read
            await pilot.pause()
            self.assertIn(request, app.pending)
            await until(pilot, lambda: app.screen.request)
            app.screen.arm(request)  # what the timer does when the question has been there long enough
            await pilot.press("y")
            await until(pilot, lambda: panel.display)  # answered: the list is back
            with lab.database() as c:
                self.assertEqual(c.execute("SELECT status FROM requests WHERE id=?", (request,)).fetchone()[0],
                                 "approved")
        with patch.object(tui_guided, "ARM_DELAY", 60):  # however slow the computer
            self.drive(steps)

    def test_a_question_listens_after_a_moment(self):
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False)
        self.call(self.connect("claude", newest()["resources"][0]["name"]), "notes__write_note", name="a", text="x")

        async def steps(app, pilot):
            await until(pilot, lambda: app.screen.armed)
        self.drive(steps)

    def test_adding_removing_and_switching_from_the_panel(self):
        mine = self.start_look()
        with contextlib.redirect_stdout(io.StringIO()):
            session.grant("host", "pypi.org:443")
        ident, codes = newest()["id"], []

        def spawn(args, cwd, output):
            self.jobs.append((args, cwd))
            code = codes.pop(0) if codes else None
            return SimpleNamespace(poll=lambda: code)

        def inside(app):
            for button in app.screen.query(Button):
                self.assertTrue(0 <= button.region.x and button.region.right <= 80, button.id)
                self.assertLessEqual(button.region.bottom, 24, button.id)

        def row(app, key):
            table = app.screen.query_one("#rows")
            table.move_cursor(row=table.get_row_index(key))

        async def ready(app, pilot, key):
            """Back on the panel, with nothing at work and this row in it."""
            await until(pilot, lambda: isinstance(app.screen, tui_guided.Home) and not app.job
                        and not app.screen.query_one("#finish").disabled
                        and key in [k.value for k in app.screen.query_one("#rows").rows])

        async def steps(app, pilot):
            panel = app.screen.query_one(tui_guided.Reach)
            self.assertTrue(panel.display)  # there at once, with nothing to open
            self.assertGreaterEqual(panel.query_one("#rows").content_region.height, 4)
            inside(app)
            await pilot.click("#website")
            await pilot.pause()
            app.screen.query_one("#value").value = "example.com"
            await pilot.click("#next")
            await pilot.pause()
            await pilot.click("#add")
            await until(pilot, lambda: self.jobs)
            self.assertEqual(self.jobs[-1][0], ["grant", "host", "example.com:443", "--session", ident])
            app.job = None
            await ready(app, pilot, "added:0")
            row(app, "added:0")
            await pilot.click("#remove")
            await pilot.pause()
            self.assertEqual(self.jobs[-1][0], ["revoke", "host", "pypi.org:443", "--session", ident])
            app.job = None
            for code in (1, 0):  # a stop that fails is not followed by a start
                del self.jobs[:]
                codes.append(code)
                await ready(app, pilot, "project")
                row(app, "project")
                await pilot.click("#change")
                await pilot.pause()
                await pilot.click("#switch")
                await until(pilot, lambda: len(self.jobs) == 1 and app.job is None if code else len(self.jobs) == 2)
                ran = [args[0] for args, _ in self.jobs]
                self.assertEqual(ran, ["stop"] if code else ["stop", "run"])
            self.assertEqual(self.jobs[-1], (["run", "claude", "--rw", "--no-grafana"], mine))

        with patch.object(tui, "spawn", spawn):
            self.drive(steps, size=(80, 24))

    def gateway_key(self, stored):
        """Stands in for `sbx secret`: what was asked for in the terminal, and whether a key is there."""
        keys, asked = list(stored), []
        for target, name, value in ((tui_access.sandboxes, "has_secret", lambda name: name in keys),
                                    (tui_access.sandboxes, "executable", lambda name: name),  # CI has no sbx
                                    (tui.Lab, "in_terminal", lambda app, argv: asked.append(argv[1:]) or True)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return asked

    async def fill_gateway(self, app, pilot, url, model="our-model"):
        form = app.screen
        self.assertIsInstance(form, tui_access.Gateway)
        form.query_one("#url").value, form.query_one("#model").value = url, model
        for button in form.query(Button):
            self.assertTrue(0 <= button.region.x and button.region.right <= 80, button.id)
            self.assertLessEqual(button.region.bottom, 24, button.id)
        await pilot.click("#use")
        await pilot.pause(0.6)

    def test_the_wizard_asks_where_the_gateway_is(self):
        asked = self.gateway_key([])

        async def steps(app, pilot):
            await self.next(pilot)
            options = app.screen.options
            list(app.screen.query(RadioButton))[[o[2] for o in options].index("gateway")].value = True
            await pilot.pause()
            await self.next(pilot)
            await self.fill_gateway(app, pilot, "http://not-https.example/v1")
            self.assertIsInstance(app.screen, tui_access.Gateway)  # said on the form, which stays
            self.assertIsNone(settings.load()["gateway"])
            box = app.screen.query_one(".box").content_region
            self.assertLessEqual(app.screen.query_one("#use").region.bottom, box.bottom)  # still in sight
            await pilot.click("#cancel")
            await pilot.pause()
            self.assertEqual((app.screen.step, asked), ("ai", []))
            await self.next(pilot)
            await self.fill_gateway(app, pilot, "https://llm.example.com/v1")
            self.assertEqual(app.screen.step, "task")
            self.assertEqual(settings.load()["gateway"],
                             {"url": "https://llm.example.com/v1", "wire": "openai", "model": "our-model"})
            self.assertEqual(asked, [["secret", "set", sandboxes.gateway_provider("https://llm.example.com/v1")]])
            await self.next(pilot)
            self.assertIn("gateway (llm.example.com)", app.screen.planned["preview"])
            await self.next(pilot)
            confirmed = json.loads(Path(self.jobs[-1][0][-1]).read_text())
            self.assertEqual(confirmed["values"]["engine"], "gateway")
        self.drive(steps, size=(80, 24))

    def test_the_expert_screen_asks_where_the_gateway_is(self):
        asked = self.gateway_key([sandboxes.gateway_provider("https://new.example.com/v1")])
        configure.set_gateway({"url": "https://old.example.com/v1", "wire": "anthropic", "model": "old"},
                              settings.revision(settings.load()))

        async def steps(app, pilot):
            await pilot.press("n")
            await pilot.pause()
            app.screen.query_one("#model").value = "gateway"
            await pilot.click("#start")
            await pilot.pause()
            self.assertEqual(app.screen.query_one("#url").value, "https://old.example.com/v1")  # to keep or edit
            self.assertEqual(app.screen.query_one("#wire").value, "anthropic")
            self.assertEqual(self.jobs, [])
            await self.fill_gateway(app, pilot, "https://new.example.com/v1")
            self.assertIn("--model", self.jobs[-1][0])
            self.assertEqual(settings.load()["gateway"]["url"], "https://new.example.com/v1")
            self.assertEqual(asked, [])  # a key is already stored
        self.drive(steps, mode="expert", size=(80, 24))

    def test_quitting_from_the_guided_screens(self):
        def fits(app):
            for button in app.screen.query(Button):
                if button.display and button.parent.display:
                    self.assertTrue(0 <= button.region.x and button.region.right <= 80, button.id)

        for how in ("button", "key"):
            async def steps(app, pilot):
                fits(app)
                await (pilot.click("#quit") if how == "button" else pilot.press("q"))
                await pilot.pause()
                self.assertFalse(app.is_running)
            self.drive(steps, size=(80, 24))

        async def home(app, pilot):
            fits(app)
            await pilot.click("#quit")
            await pilot.pause()
            self.assertFalse(app.is_running)
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False)
        self.drive(home, size=(80, 24))

    def test_the_logo_gives_way_to_a_small_terminal(self):
        async def steps(app, pilot):
            mark = app.screen.query_one(tui_widgets.Logo)
            self.assertEqual(mark.display, expected)
            self.assertLessEqual(app.screen.query_one("#next").region.bottom, app.size.height)
            self.assertTrue(list(app.screen.query(RadioButton)) == [])
        for size, expected in (((100, 44), True), ((100, 24), False)):
            self.drive(steps, size=size)

def load_tests(loader, tests, pattern):
    return unittest.TestSuite(case(n) for case in (Guided, Screens) for n in vars(case) if n.startswith("test_"))
