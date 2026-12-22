"""Offline checks of the full-screen interface. Skipped without Textual."""
import asyncio
import contextlib
import importlib.util
import io
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_lab  # puts the source folder on sys.path
from agentlab import cli, desktop, lab, paths, session

HAS_TEXTUAL = bool(importlib.util.find_spec("textual"))
if HAS_TEXTUAL:
    from textual.widgets import DataTable, Input, Select, Static
    from agentlab import tui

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
        asyncio.run(main())

    async def armed(self, pilot):
        await pilot.pause(tui.ARM_DELAY + 0.3)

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
            for key, button in (("r", "#approve"), ("n", "#start")):
                await pilot.press(key)
                await pilot.pause()
                region = app.screen.query_one(button).region
                self.assertTrue(region.height and app.screen.region.contains_region(region), (button, region))
                await pilot.press("escape")
                await pilot.pause()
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
            await pilot.pause(0.5)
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
            await pilot.pause(0.5)
            self.assertEqual(app.screen.query_one("#boxes", DataTable).row_count, 1)
            await pilot.press("d")
            await pilot.pause()
            self.assertEqual(self.jobs, [])
            await pilot.click("#delete")
            await pilot.pause()
            self.assertEqual(self.jobs[0][0], ["sandboxes", "rm", name])
        self.drive(steps)

@unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
class ChildCommand(test_lab.LabCase):
    def test_it_does_not_import_from_the_folder_it_runs_in(self):
        (self.project / "agentlab").mkdir()
        (self.project / "agentlab" / "__init__.py").write_text("raise SystemExit('planted')")
        log = self.tmp / "out"
        with open(log, "w") as output:
            code = tui.spawn(["--version"], str(self.project), output).wait(timeout=60)
        self.assertEqual(code, 0, log.read_text())
        self.assertIn("agentlab ", log.read_text())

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
