"""Offline checks of the full-screen interface. Skipped without Textual."""
import asyncio
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_lab  # puts the source folder on sys.path
from test_lab import until
from dr_tako import cli, configure, desktop, lab, paths, session, settings

HAS_TEXTUAL = bool(importlib.util.find_spec("textual"))
if HAS_TEXTUAL:
    from textual.widgets import DataTable, Input, Markdown, OptionList, Select, Static, TextArea
    from dr_tako import tui

@unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
class Screen(test_lab.LabCase):
    def setUp(self):
        super().setUp()
        self.jobs, self.output, self.exit_code = [], "done\n", 0
        for target, name, value in (
                (session, "preflight", lambda *a: None), (session, "compose_runner", lambda grafana: self.fake.compose),
                (session, "start_netwatch", lambda session_id: None), (desktop, "notify", lambda *a: None),
                (tui, "spawn", self.spawn)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def spawn(self, args, cwd, output):
        self.jobs.append((args, cwd))
        output.write(self.output)
        return SimpleNamespace(poll=lambda: self.exit_code)

    def start(self, agent="claude", folder=None):
        with contextlib.redirect_stdout(io.StringIO()):
            session.start(agent, terminals=False, browser=False, project=folder, share="rw" if folder else None)
        return max(session.sessions(), key=lambda m: m["started"])

    def pend(self, manifest, text="x"):
        record = manifest["resources"][0]
        connection = self.connect(record["agent"], record["name"])
        return self.call(connection, "notes__write_note", name="a", text=text)["id"]

    def status_of(self, request):
        with lab.database() as c:
            return c.execute("SELECT status FROM requests WHERE id=?", (request,)).fetchone()[0]

    def drive(self, steps, size=(120, 45)):
        async def main():
            app = tui.Lab()
            async with app.run_test(size=size) as pilot:
                await pilot.pause()
                await steps(app, pilot)
                if app.is_running:  # the output log measures its lines in a thread, which must not outlive the app
                    await app.workers.wait_for_complete()
        asyncio.run(main())

    async def armed(self, pilot):
        await until(pilot, lambda: getattr(pilot.app.screen, "armed", False))

    def test_sessions_and_requests_are_listed(self):
        manifest = self.start()
        request = self.pend(manifest)

        async def steps(app, pilot):
            self.assertEqual(tui.key_of(app.sessions_table), manifest["id"])
            self.assertEqual(tui.key_of(app.requests_table), request)
            self.assertEqual(app.sessions_table.row_count, 1)
        self.drive(steps)

    def test_dialog_buttons_fit_a_small_terminal(self):
        self.pend(self.start(), "a long line of text\n" * 200)

        async def steps(app, pilot):
            for key, button in (("r", "#approve"), ("n", "#start"), ("f", "#next"), ("e", "#save")):
                await pilot.press(key)
                await pilot.pause()
                region = app.screen.query_one(button).region
                self.assertTrue(region.height and app.screen.region.contains_region(region), (button, region))
                await pilot.press("escape")
                await pilot.pause()
        self.drive(steps, size=(80, 24))

    def test_buttons_and_long_questions_fit_a_small_terminal(self):
        async def steps(app, pilot):
            for button in app.query("#bar Button"):
                self.assertTrue(app.screen.region.contains_region(button.region), (button.id, button.region))
            app.push_screen(tui.Choice("Save these changes?\n" + "a long change line\n" * 60, ("save", "Save")))
            await pilot.pause()
            for ident in ("#cancel", "#save"):
                region = app.screen.query_one(ident).region
                self.assertTrue(region.height and app.screen.region.contains_region(region), (ident, region))
            self.assertEqual(app.focused.id, "cancel")
        self.drive(steps, size=(80, 24))

    def test_approve_and_deny(self):
        manifest = self.start()
        first, second = self.pend(manifest, "one"), self.pend(manifest, "two")

        async def steps(app, pilot):
            await pilot.press("r")
            await self.armed(pilot)
            await pilot.press("y")
            await pilot.pause()
            self.assertEqual([self.status_of(first), self.status_of(second)], ["approved", "pending"])
            app.requests_table.focus()
            await pilot.press("enter")
            await self.armed(pilot)
            await pilot.press("n")
            await pilot.pause()
            self.assertEqual(self.status_of(second), "denied")
        self.drive(steps)

    def test_keys_typed_at_once_do_not_decide(self):
        request = self.pend(self.start())

        async def steps(app, pilot):
            await pilot.press("r", "y", "enter")  # Enter lands on Skip, which has the focus
            await pilot.pause()
            self.assertEqual(self.status_of(request), "pending")
        with patch.object(tui, "ARM_DELAY", 60):  # however slow the computer
            self.drive(steps)

    def test_output_is_measured_without_a_thread(self):
        async def steps(app, pilot):
            before = len(app.workers)
            app.output.write_line("x" * 300)
            self.assertEqual(len(app.workers), before)
            self.assertGreaterEqual(app.output.virtual_size.width, 300)
        self.drive(steps)

    def test_arguments_are_shown_as_text(self):
        self.pend(self.start(), "[bold red]\x1b[2J")

        async def steps(app, pilot):
            await pilot.press("r")
            await pilot.pause()
            shown = str(app.screen.query_one("#arguments", Static).render())
            self.assertIn("[bold red]", shown)
            self.assertIn("\\u001b[2J", shown)
        self.drive(steps)

    def test_a_request_that_expired_is_not_approved(self):
        request = self.pend(self.start())

        async def steps(app, pilot):
            await pilot.press("r")
            await self.armed(pilot)
            lab.halt()
            await pilot.press("y")
            await pilot.pause()
            self.assertEqual(self.status_of(request), "cancelled")
        self.drive(steps)

    def test_halt_and_resume(self):
        async def steps(app, pilot):
            await pilot.press("h")
            await pilot.pause()
            self.assertTrue(lab.halted())
            await pilot.press("h")
            await pilot.pause()
            await pilot.press("enter")  # Cancel has the focus
            await pilot.pause()
            self.assertTrue(lab.halted())
            await pilot.press("h")
            await pilot.pause()
            await pilot.click("#resume")
            await pilot.pause()
            self.assertFalse(lab.halted())
        self.drive(steps)

    def test_stop_the_highlighted_session(self):
        manifest = self.start()

        async def steps(app, pilot):
            await pilot.press("s")
            await pilot.pause()
            await pilot.click("#stop")
            await until(pilot, lambda: self.jobs and app.job is None)
            self.assertEqual(self.jobs, [(["stop", "--session", manifest["id"]], str(self.project))])
            self.assertIn("done", "\n".join(app.output.lines))
            self.assertIsNone(app.job)
            self.assertFalse(list(paths.RUN.glob("tui-*.log")))
        self.drive(steps)

    def test_new_session(self):
        other = self.tmp / "other"
        other.mkdir()

        async def steps(app, pilot):
            await pilot.press("n")
            await pilot.pause()
            app.screen.query_one("#folder", Input).value = str(other)
            app.screen.query_one("#agent", Select).value = "codex"
            app.screen.query_one("#share", Select).value = "clone"
            await pilot.click("#start")
            await pilot.pause()
            self.assertEqual(self.jobs, [(["run", "codex", "--clone"], str(other))])
        self.drive(steps)

    def test_new_session_sharing_choices(self):
        self.assertEqual(tui.run_args("claude", "default", "", ""), ["run", "claude"])
        self.assertEqual(tui.run_args("claude", "rw", "", ""), ["run", "claude", "--rw"])

        async def steps(app, pilot):
            await pilot.press("n")
            await pilot.pause()
            self.assertEqual(app.screen.query_one("#share", Select).value, "default")
        self.drive(steps)

    def test_first_run_asks_for_the_model_first(self):
        paths.HOME.mkdir(parents=True, exist_ok=True)
        (paths.HOME / "choose-model").write_text("")
        asked = []

        async def steps(app, pilot):
            app.in_terminal = lambda argv: asked.append(argv[-1]) or False
            await pilot.press("n")
            await pilot.pause()
            await pilot.click("#start")
            await pilot.pause()
            self.assertEqual((asked, self.jobs), (["setup"], []))
        self.drive(steps)

    def test_one_operation_at_a_time_and_no_quit_during_it(self):
        self.exit_code = None  # still running

        async def steps(app, pilot):
            await pilot.press("d", "d", "q")
            await pilot.pause()
            self.assertEqual(len(self.jobs), 1)
            self.assertTrue(app.is_running)
        self.drive(steps)

    def test_delete_a_sandbox_after_asking(self):
        self.start()
        with contextlib.redirect_stdout(io.StringIO()):
            session.stop()
        name, = session.known_sandboxes()

        async def steps(app, pilot):
            await pilot.press("b")
            await until(pilot, lambda: app.screen.query("#boxes") and app.screen.query_one("#boxes").row_count == 1)
            await pilot.press("d")
            await pilot.pause()
            self.assertEqual(self.jobs, [])
            await pilot.click("#delete")
            await pilot.pause()
            self.assertEqual(self.jobs[0][0], ["sandboxes", "rm", name])
        self.drive(steps)

    def test_add_a_folder_and_a_website_after_asking(self):
        manifest = self.start()
        data = (self.tmp / "data-to-share").resolve()
        data.mkdir()

        async def steps(app, pilot):
            await pilot.click("#bar-add_folder")
            await pilot.pause()
            app.screen.query_one("#value", Input).value = str(data)
            await pilot.click("#next")
            await pilot.pause()
            self.assertEqual(self.jobs, [])  # asked first
            await pilot.click("#add")
            await until(pilot, lambda: len(self.jobs) == 1 and app.job is None)
            await pilot.press("w")
            await pilot.pause()
            app.screen.query_one("#value", Input).value = "PyPI.org"
            await pilot.press("enter")
            await pilot.pause()
            await pilot.click("#add")
            await until(pilot, lambda: len(self.jobs) == 2 and app.job is None)
            self.assertEqual([args for args, _ in self.jobs],
                             [["grant", "folder", f"{data}:ro", "--session", manifest["id"]],
                              ["grant", "host", "pypi.org:443", "--session", manifest["id"]]])
        self.drive(steps)

    def test_remove_added_access(self):
        manifest = self.start()
        manifest["grants"] = [{"kind": "host", "value": "pypi.org:443"}]
        session.save_manifest(manifest)

        async def steps(app, pilot):
            await pilot.press("x")
            await pilot.pause()
            await pilot.press("d")
            await pilot.pause()
            self.assertEqual(self.jobs[0][0], ["revoke", "host", "pypi.org:443", "--session", manifest["id"]])
        self.drive(steps)

    def test_edit_project_settings(self):
        folder = str(self.project)

        async def steps(app, pilot):
            await pilot.press("e")
            await pilot.pause()
            editor = app.screen
            text = editor.query_one("#text", TextArea)
            text.text = "not json"
            await pilot.press("ctrl+s")
            await pilot.pause()
            self.assertIs(app.screen, editor)
            self.assertIn("Not saved", str(editor.query_one("#problem", Static).render()))
            text.text = json.dumps({"project": folder, "defaults": {},
                                    "sandboxes": {"opencode": {"egress": ["pypi.org:443"]}}})
            await pilot.press("ctrl+s")
            await pilot.pause()
            self.assertIn("ACCESS", str(app.screen.query_one(Static).render()))
            self.assertFalse(settings.project_file(folder).exists())
            await pilot.click("#save")
            await pilot.pause()
            self.assertEqual(settings.load_project(folder)["sandboxes"]["opencode"], {"egress": ["pypi.org:443"]})
        self.drive(steps)

    def test_browse_and_add_examples(self):
        folder = str(self.project)

        async def steps(app, pilot):
            await pilot.press("e")
            await pilot.pause()
            editor = app.screen
            text = editor.query_one("#text", TextArea)
            await pilot.press("ctrl+o")
            await pilot.pause()
            options, use = editor.query_one("#examples-list", OptionList), editor.query_one("#use")
            shown = lambda: str(editor.query_one("#detail", Static).render())
            for ident in ("#examples-list", "#details", "#back", "#use"):
                region = editor.query_one(ident).region
                self.assertTrue(region.height >= 3 and editor.region.contains_region(region), (ident, region))
            self.assertIn("Gives: `pip install` works.", shown())
            await pilot.press("down")
            await pilot.pause()
            self.assertIn("Node packages", shown())
            await pilot.click("#use")
            await pilot.pause()
            await pilot.press("ctrl+o")
            await pilot.pause()
            options.highlighted = options.get_option_index("project-reference")
            await pilot.pause()
            await pilot.click("#use")
            await pilot.pause()
            defaults = json.loads(text.text)["defaults"]
            self.assertEqual(defaults, {"egress": ["registry.npmjs.org:443"],
                                        "folders": ["/Users/you/data/reference:ro"]})
            await pilot.press("ctrl+o")
            for ident in ("lab-approvals", "guide-all"):
                options.highlighted = options.get_option_index(ident)
                await until(pilot, lambda: use.disabled)
            await until(pilot, lambda: "## Limits" in editor.query_one("#guide-text", Markdown).source)
            options.highlighted = options.get_option_index("guide-examples")
            await until(pilot, lambda: "## Limits" not in editor.query_one("#guide-text", Markdown).source)
            await pilot.press("end")  # the last entry is reachable from the keyboard
            await pilot.pause()
            self.assertEqual(options.highlighted, options.option_count - 1)
            await pilot.press("escape")  # leaves the examples, not the editor
            await pilot.pause()
            self.assertIs(app.screen, editor)
            text.text = text.text.replace("/Users/you/data/reference", folder + "-ref")
            Path(folder + "-ref").mkdir()
            await pilot.press("ctrl+s")
            await pilot.pause()
            await pilot.click("#save")
            await pilot.pause()
            self.assertEqual(settings.load_project(folder)["defaults"]["egress"], ["registry.npmjs.org:443"])
        self.drive(steps, size=(80, 24))

    def test_update_images_from_the_sandboxes_window(self):
        async def steps(app, pilot):
            with patch.object(tui.Lab, "start_job") as job:
                await pilot.press("b")
                await pilot.pause()
                await pilot.press("u")
                await pilot.pause()
                job.assert_called_once_with(["update"])
        self.drive(steps)

    def test_add_a_server_runs_nothing_before_you_say_so(self):
        asked = []
        real = configure.server_tool_names
        command = f"python3 {test_lab.ROOT / 'tests' / 'notes_server.py'} {self.tmp / 'more'}"

        async def steps(app, pilot):
            await pilot.press("m")
            await pilot.pause()
            for answer in ("#cancel", "#run"):
                await pilot.press("a")
                await pilot.pause()
                app.screen.query_one("#name", Input).value = "more"
                app.screen.query_one("#address", Input).value = command
                await pilot.click("#next")
                await pilot.pause()
                self.assertEqual(asked, [])
                await pilot.click(answer)
                await pilot.pause(0.5)
            for _ in range(40):
                if app.screen.query("#save"):
                    break
                await pilot.pause(0.25)
            self.assertEqual(asked, ["more"])
            await pilot.click("#save")
            await pilot.pause(1)
            document = settings.load()
            self.assertIn("more", document["servers"])
            self.assertEqual(document["policy"]["tools"]["more__write_note"], "approval")
            self.assertEqual(app.screen.query_one("#servers", DataTable).row_count, 2)

        def names(name, server):
            asked.append(name)
            return real(name, server)
        with patch.object(configure, "server_tool_names", names):
            self.drive(steps)

@unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
class ChildCommand(test_lab.LabCase):
    def test_it_does_not_import_from_the_folder_it_runs_in(self):
        (self.project / "dr_tako").mkdir()
        (self.project / "dr_tako" / "__init__.py").write_text("raise SystemExit('planted')")
        log = self.tmp / "out"
        with open(log, "w") as output:
            code = tui.spawn(["--version"], str(self.project), output).wait(timeout=60)
        self.assertEqual(code, 0, log.read_text())
        self.assertIn("dr-tako ", log.read_text())

class Entry(test_lab.LabCase):
    def terminal(self, textual):
        tty = SimpleNamespace(isatty=lambda: True, write=lambda text: None, flush=lambda: None)
        spec = object() if textual else None
        return (patch.object(sys, "stdin", tty), patch.object(sys, "stdout", tty),
                patch.object(cli.importlib.util, "find_spec", lambda name: spec))

    def test_no_command_opens_the_screen_in_a_terminal(self):
        for textual, opened in ((True, True), (False, False)):
            first, second, third = self.terminal(textual)
            with first, second, third, patch.object(cli, "dispatch") as dispatch:
                cli.main([])
            self.assertEqual(dispatch.called, opened)

    def test_stop_one_session_by_id(self):
        with patch.object(session, "preflight", lambda *a: None), \
                patch.object(session, "compose_runner", lambda grafana: self.fake.compose), \
                patch.object(session, "start_netwatch", lambda session_id: None), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for agent in ("claude", "codex"):  # two sessions without a folder: only the id tells them apart
                session.start(agent, terminals=False, browser=False)
            first, second = sorted(session.sessions(), key=lambda m: m["started"])
            cli.main(["stop", "--session", second["id"]])
            self.assertEqual([m["id"] for m in session.sessions()], [first["id"]])
            with self.assertRaises(SystemExit):
                cli.main(["stop", "--session", second["id"]])
            self.assertEqual(len(session.sessions()), 1)

if __name__ == "__main__":
    unittest.main()
