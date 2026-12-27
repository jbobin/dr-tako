"""The git work around a clone, with real git: `sbx exec` runs in a second repository that stands for the clone."""
import asyncio
import contextlib
import importlib.util
import io
import os
import subprocess
import threading
import unittest
from unittest.mock import patch

import test_lab  # puts the source folder on sys.path
from dr_tako import cli, gitflow, paths, sandboxes, session

HAS_TEXTUAL = bool(importlib.util.find_spec("textual"))
if HAS_TEXTUAL:
    from dr_tako import tui, tui_git, tui_guided

NAME = "dr-tako-clone"

class CloneCase(test_lab.LabCase):
    def setUp(self):
        super().setUp()
        base = (self.tmp / "git").resolve()
        self.repo, self.clone = base / "repo", base / "clone"
        self.repo.mkdir(parents=True)
        self.git(self.repo, "init", "-q", "-b", "main")
        self.identity(self.repo, "You")
        self.commit(self.repo, "a.txt", "one\n", "first")
        subprocess.run(["git", "clone", "-q", str(self.repo), str(self.clone)], check=True, capture_output=True)
        self.identity(self.clone, "Agent")
        remote = f"sandbox-{NAME}"
        self.git(self.repo, "remote", "add", remote, str(self.clone))
        self.git(self.repo, "config", "--add", f"remote.{remote}.fetch", f"+refs/heads/*:refs/sandboxes/{NAME}/*")
        self.state, self.stopped = "running", []
        plain = sandboxes.cli

        def fake(*args, **kwargs):
            if args[:2] == ("sbx", "exec"):
                command = [str(a).replace("/run/sandbox/source", str(self.repo)) for a in args[3:]]
                command = [str(self.clone) if a == str(self.repo) and command[index - 1] in ("-C", "sh") else a
                           for index, a in enumerate(command)]
                return subprocess.run(command, capture_output=True, text=True, check=kwargs.get("check", True))
            if args[:2] == ("sbx", "stop"):
                self.stopped.append(args[2])
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[0] == "git":
                return subprocess.run(args, capture_output=True, text=True, check=kwargs.get("check", True))
            return plain(*args, **kwargs)

        for target, name, value in ((sandboxes, "cli", fake), (sandboxes, "states", lambda: {NAME: self.state}),
                                    (sandboxes, "executable", lambda name: name)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        paths.RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
        session.save_known([NAME])
        session.write_json(paths.RUN / "origins.json",
                           {NAME: {"agent": "claude", "project": str(self.repo), "clone": str(self.repo)}})
        self.folder = str(self.repo)

    def git(self, where, *args):
        return subprocess.run(["git", "-C", str(where), *args], check=True, capture_output=True, text=True).stdout.strip()

    def identity(self, where, who):
        self.git(where, "config", "user.name", who)
        self.git(where, "config", "user.email", f"{who.lower()}@example.org")
        self.git(where, "config", "commit.gpgsign", "false")

    def write(self, where, name, text):
        (where / name).parent.mkdir(parents=True, exist_ok=True)
        (where / name).write_text(text)

    def commit(self, where, name, text, message):
        self.write(where, name, text)
        self.git(where, "add", "-A")
        self.git(where, "commit", "-qm", message)
        return self.git(where, "rev-parse", "HEAD")

    def command(self, *args):
        out = io.StringIO()
        here = os.getcwd()
        os.chdir(self.repo)
        try:
            with contextlib.redirect_stdout(out):
                cli.main(["git", *args])
        finally:
            os.chdir(here)
        return out.getvalue()

class Looking(CloneCase):
    def test_status_and_diff(self):
        sha = self.commit(self.clone, "b.txt", "two\n", "add b")
        self.commit(self.repo, "c.txt", "mine\n", "yours")
        self.write(self.clone, "a.txt", "changed\n")
        self.write(self.clone, "new.txt", "n\n")
        found = gitflow.status(self.folder, NAME)
        self.assertEqual(found["commits"], [(sha, "add b")])
        self.assertEqual(sorted(path for _, path in found["files"]), ["a.txt", "new.txt"])
        self.assertEqual((found["behind"], found["branch"]), (1, "main"))
        self.assertIn("+two", self.command("diff"))
        uncommitted = self.command("diff", "--uncommitted")
        self.assertIn("+changed", uncommitted)
        self.assertNotIn("+two", uncommitted)
        # looking changed neither the clone's index nor yours
        self.assertEqual(self.git(self.clone, "diff", "--cached", "--name-only"), "")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")

    def test_what_the_agent_writes_cannot_act_on_the_terminal(self):
        self.commit(self.clone, "evil\x1b[2J.txt", "x\x1b]0;title\x07\u202e\n", "hi \x1b[31m")
        self.write(self.clone, "Makefile", "all:\n")
        shown = self.command("diff") + self.command("diff", "--uncommitted")
        self.assertFalse(set("\x1b\x07\u202e") & set(shown))
        self.assertIn("may run code", shown)

    def test_tags_and_external_diff_stay_out(self):
        self.commit(self.clone, "b.txt", "two\n", "add b")
        self.git(self.clone, "tag", "v9")
        self.git(self.repo, "config", "diff.external", "false")
        self.command("diff")
        self.assertEqual(self.git(self.repo, "tag"), "")

    def test_a_stopped_sandbox_is_stopped_again(self):
        self.state = "stopped"
        self.command("status")
        self.assertEqual(self.stopped, [NAME])

    def test_another_repository_has_no_clone(self):
        with self.assertRaisesRegex(ValueError, "No sandbox"):
            gitflow.choose(str(self.clone))

class Marks(unittest.TestCase):
    def test_what_deserves_a_look(self):
        for path, old, new, why in (
                ("build.sh", "100755", "100755", "is a program"), ("new.sh", "000000", "100755", "made executable"),
                ("sub/Dockerfile", "100644", "100644", "may run code"), ("makefile", "100644", "100644", "may run code"),
                (".mcp.json", "000000", "100644", "agent"), ("docs/CLAUDE.md", "100644", "100644", "agent"),
                (".codex/config.toml", "000000", "100644", "agent"), (".github/x.yml", "100644", "100644", "may run"),
                ("a", "100644", "120000", "symbolic link")):
            self.assertIn(why, gitflow.reason(path, old, new) or "", path)
        self.assertIsNone(gitflow.reason("src/main.py", "100644", "100644"))

class Committing(CloneCase):
    def test_commit_takes_exactly_what_was_shown(self):
        self.write(self.clone, "b.txt", "seen\n")
        self.command("diff", "--uncommitted")
        self.write(self.clone, "b.txt", "written after you looked\n")
        self.write(self.clone, "c.txt", "also later\n")
        self.assertIn("changed since you looked", self.command("commit", "-m", "take it", "--yes"))
        self.assertEqual(self.git(self.clone, "show", "HEAD:b.txt"), "seen")
        self.assertEqual(self.git(self.clone, "log", "-1", "--format=%an %s"), "You take it")
        self.assertEqual((self.clone / "b.txt").read_text(), "written after you looked\n")
        self.assertIn("c.txt", self.git(self.clone, "status", "--porcelain"))
        self.assertIn("take it", self.git(self.repo, "log", "-1", "--format=%s", f"refs/sandboxes/{NAME}/main"))

    def test_a_commit_of_the_agent_in_between_stops_yours(self):
        self.write(self.clone, "b.txt", "x\n")
        planned = gitflow.pending(self.folder, NAME)
        theirs = self.commit(self.clone, "d.txt", "d\n", "agent")
        with self.assertRaisesRegex(ValueError, "in the meantime"):
            gitflow.commit(self.folder, NAME, planned, "mine")
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), theirs)

    def test_discard_keeps_a_copy(self):
        self.write(self.clone, "a.txt", "changed\n")
        self.write(self.clone, "new.txt", "n\n")
        out = self.command("discard", "--yes")
        self.assertEqual(self.git(self.clone, "status", "--porcelain"), "")
        ref = out.split("git show ")[1].strip()
        self.assertEqual(self.git(self.repo, "show", f"{ref}:new.txt"), "n")
        self.assertIn("Nothing uncommitted", self.command("discard", "--yes"))

class Applying(CloneCase):
    def test_apply_takes_what_was_shown(self):
        seen = self.commit(self.clone, "b.txt", "two\n", "add b")
        self.command("diff")
        self.commit(self.clone, "later.txt", "x\n", "unseen")
        self.assertIn("1 newer commit(s)", self.command("apply", "--yes"))
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), seen)
        self.assertFalse((self.repo / "later.txt").exists())
        self.command("apply", "--yes")  # what was seen is in: now the rest, shown first
        self.assertTrue((self.repo / "later.txt").exists())
        self.assertIn("already has", self.command("apply", "--yes"))

    def test_a_new_sandbox_of_the_same_name_starts_unseen(self):
        old = self.commit(self.clone, "old.txt", "o\n", "old work")
        self.command("diff")
        session.remove_sandboxes([], [NAME])
        self.git(self.clone, "reset", "-q", "--hard", "HEAD~1")
        new = self.commit(self.clone, "new.txt", "n\n", "new work")
        self.assertNotEqual(old, new)
        self.assertEqual(gitflow.plan_apply(self.folder, NAME)["commit"], new)

    def test_looking_at_another_branch_does_not_change_what_apply_takes(self):
        self.git(self.clone, "checkout", "-qb", "side")
        side = self.commit(self.clone, "side.txt", "s\n", "side")
        self.git(self.clone, "checkout", "-q", "main")
        main = self.commit(self.clone, "b.txt", "two\n", "add b")
        self.command("diff")
        self.command("diff", "--from", "side")
        self.assertEqual(gitflow.plan_apply(self.folder, NAME)["commit"], main)
        self.commit(self.clone, "more.txt", "m\n", "more")
        self.assertEqual(gitflow.plan_apply(self.folder, NAME, "side")["commit"], side)

    def test_no_hook_of_the_agent_runs(self):
        self.git(self.repo, "config", "core.hooksPath", "tracked")
        ran = self.tmp / "ran"
        for hook in ("post-merge", "post-checkout", "post-commit"):
            self.write(self.clone, f"tracked/{hook}", f"#!/bin/sh\ntouch {ran}\n")
            (self.clone / "tracked" / hook).chmod(0o755)
        self.commit(self.clone, "b.txt", "two\n", "hooks")
        self.assertIn("made executable", self.command("apply", "--yes"))
        self.assertTrue((self.repo / "tracked" / "post-merge").exists())
        self.assertFalse(ran.exists())

    def test_a_conflict_or_unsaved_work_changes_nothing(self):
        self.commit(self.clone, "n.txt", "n\n", "fine")
        self.commit(self.clone, "a.txt", "agent\n", "clash")
        mine = self.commit(self.repo, "a.txt", "you\n", "mine")
        for flags in ((), ("--pick",)):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as errors:
                self.command("apply", "--yes", *flags)
            self.assertIn("conflicts in a.txt", errors.getvalue())
            self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), mine)
            self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.write(self.repo, "a.txt", "unsaved\n")
        planned = gitflow.plan_apply(self.folder, NAME)
        with self.assertRaisesRegex(ValueError, "uncommitted"):
            gitflow.apply(self.folder, planned)
        gitflow.apply(self.folder, planned, "branch", "agent-work")  # needs no clean tree
        self.assertEqual(self.git(self.repo, "rev-parse", "agent-work"), planned["commit"])
        self.assertEqual((self.repo / "a.txt").read_text(), "unsaved\n")

    def test_cherry_pick(self):
        self.commit(self.clone, "b.txt", "two\n", "add b")
        self.commit(self.repo, "c.txt", "c\n", "mine")
        self.command("apply", "--pick", "--yes")
        self.assertEqual(self.git(self.repo, "log", "--format=%s", "-3").split("\n"), ["add b", "mine", "first"])

class Syncing(CloneCase):
    def test_fast_forward_merge_and_conflict(self):
        self.assertIn("already has", self.command("sync"))
        mine = self.commit(self.repo, "c.txt", "c\n", "mine")
        self.assertIn("got 1", self.command("sync"))
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), mine)
        self.commit(self.clone, "b.txt", "b\n", "agent")
        self.commit(self.repo, "d.txt", "d\n", "more")
        with self.assertRaisesRegex(ValueError, "--merge"):
            gitflow.sync(self.folder, NAME)
        self.assertEqual(gitflow.sync(self.folder, NAME, merge=True), 1)
        self.assertTrue((self.clone / "d.txt").exists())
        theirs = self.commit(self.clone, "a.txt", "agent\n", "clash")
        self.commit(self.repo, "a.txt", "you\n", "clash too")
        with self.assertRaisesRegex(ValueError, "conflict"):
            gitflow.sync(self.folder, NAME, merge=True)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), theirs)
        self.assertEqual(self.git(self.clone, "status", "--porcelain"), "")

    def test_uncommitted_work_is_not_merged_over(self):
        self.write(self.clone, "a.txt", "wip\n")
        with self.assertRaisesRegex(ValueError, "uncommitted"):
            gitflow.sync(self.folder, NAME)

class Downloading(CloneCase):
    """The address of GitHub leads to a repository on this computer, by a Git setting."""
    ADDRESS = "https://github.com/me/project"

    def setUp(self):
        super().setUp()
        home = self.tmp / "git-home"
        home.mkdir()
        (home / ".gitconfig").write_text(f'[url "file://{self.repo}"]\n\tinsteadOf = {self.ADDRESS}.git\n'
                                         f'[url "file://{home}/none"]\n\tinsteadOf = https://github.com/me/none.git\n')
        patcher = patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.into = (self.tmp / "downloaded").resolve()

    def test_which_addresses_are_accepted(self):
        for text in (self.ADDRESS, self.ADDRESS + ".git", self.ADDRESS + "/", " me/project ", "github.com/me/project"):
            self.assertEqual(gitflow.github_address(text), (self.ADDRESS + ".git", "me", "project"), text)
        self.assertEqual(gitflow.github_address("git@github.com:me/a.b.git")[0], "git@github.com:me/a.b.git")
        for text in ("", "project", "https://tok@github.com/me/project", "https://example.com/me/project",
                     "--upload-pack=x/y", "ext::sh/x", "me/..", "https://github.com/me/project/tree/main", "/tmp/x"):
            with self.subTest(text), self.assertRaises(ValueError):
                gitflow.github_address(text)

    def test_into_a_new_or_an_empty_folder_and_then_reused(self):
        empty = self.into.with_name("empty")
        empty.mkdir()
        for folder in (self.into, empty):
            self.assertEqual(gitflow.download(self.ADDRESS, str(folder)), (str(folder), True))
            self.assertEqual(sorted(p.name for p in folder.iterdir()), [".git", "a.txt"])
            self.assertEqual(self.git(folder, "status", "--porcelain"), "")
        with patch.object(gitflow, "yours", side_effect=AssertionError("downloaded again")):
            self.assertEqual(gitflow.download("git@github.com:Me/project", str(self.into)), (str(self.into), False))
            with self.assertRaisesRegex(ValueError, "not empty.*other"):
                gitflow.download("me/other", str(self.into))

    def test_a_folder_in_use_is_left_alone(self):
        self.into.mkdir()
        (self.into / "mine.txt").write_text("mine")
        with self.assertRaisesRegex(ValueError, "not empty"):
            gitflow.download(self.ADDRESS, str(self.into))
        self.assertEqual([p.name for p in self.into.iterdir()], ["mine.txt"])
        for folder in ("", "relative", str(self.tmp / "no" / "parent")):
            with self.assertRaises(ValueError):
                gitflow.download(self.ADDRESS, folder)

    def test_a_failed_download_leaves_nothing(self):
        with self.assertRaisesRegex(ValueError, "could not be downloaded"):
            gitflow.download("me/none", str(self.into))
        self.assertFalse(self.into.exists())
        self.into.mkdir()
        with patch.object(gitflow, "yours", side_effect=subprocess.TimeoutExpired("git", 600)):
            with self.assertRaisesRegex(ValueError, "too long"):
                gitflow.download(self.ADDRESS, str(self.into))
        self.assertEqual(list(self.into.iterdir()), [])

    def test_a_protected_folder_is_refused_before_downloading(self):
        paths.HOME.mkdir(parents=True, exist_ok=True)
        folder = paths.HOME / "inside"
        with patch.object(gitflow, "yours", side_effect=AssertionError("downloaded")):
            with self.assertRaisesRegex(ValueError, "may not be shared"):
                gitflow.download(self.ADDRESS, str(folder))
        self.assertFalse(folder.exists())

class Pushing(CloneCase):
    def setUp(self):
        super().setUp()
        self.remote = (self.tmp / "git" / "origin.git").resolve()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.git(self.repo, "remote", "add", "origin", str(self.remote))
        self.git(self.repo, "push", "-q", "origin", "main")

    def test_push_sends_what_was_shown_to_its_own_branch(self):
        self.assertIn("already has", self.command("push", "--yes"))
        seen = self.commit(self.clone, "b.txt", "two\n", "add b")
        self.command("diff")
        self.commit(self.clone, "later.txt", "x\n", "unseen")
        out = self.command("push", "--pr", "--yes")
        self.assertEqual(self.git(self.remote, "rev-parse", f"dr-tako/{NAME}"), seen)
        self.assertIn("on your Git server", out)

    def test_never_the_default_branch_or_a_forced_push(self):
        self.commit(self.clone, "b.txt", "two\n", "add b")
        for to in ("main", "master"):
            with self.assertRaisesRegex(ValueError, "branch of its own"):
                gitflow.plan_push(self.folder, NAME, to=to)
        for remote in (f"sandbox-{NAME}", "--mirror"):
            with self.assertRaisesRegex(ValueError, "not a remote"):
                gitflow.plan_push(self.folder, NAME, remote)
        theirs = self.git(self.repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "someone else")
        self.git(self.repo, "push", "-q", "origin", f"{theirs}:refs/heads/shared")
        planned = gitflow.plan_push(self.folder, NAME, to="shared")
        with self.assertRaisesRegex(ValueError, "git -C"):
            gitflow.push(self.folder, planned)
        self.assertEqual(self.git(self.remote, "rev-parse", "shared"), theirs)

    def test_pull_request_address_without_password(self):
        planned = {"commits": [("a" * 40, "t")], "name": NAME, "branch": "dr-tako/x",
                   "url": "https://user:secret@github.com/me/proj.git"}
        with patch.object(gitflow.shutil, "which", lambda name: None):
            said = gitflow.pull_request(planned)
        self.assertIn("https://github.com/me/proj/compare/dr-tako/x", said)
        self.assertNotIn("secret", said + gitflow.without_password(planned["url"]))

@unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
class Screen(CloneCase):
    def drive(self, steps):
        async def main():
            app = tui.Lab()
            async with app.run_test(size=(120, 45)) as pilot:
                await pilot.pause()
                await steps(app, pilot)
                await app.workers.wait_for_complete()
        here = os.getcwd()
        os.chdir(self.repo)
        try:
            asyncio.run(main())
        finally:
            os.chdir(here)

    def test_review_commit_and_apply(self):
        self.write(self.clone, "b.txt", "from the agent\n")

        async def settle(app, pilot):
            for _ in range(3):
                await app.workers.wait_for_complete()
                await pilot.pause()

        async def steps(app, pilot):
            await pilot.press("c")
            await settle(app, pilot)
            dialog = app.screen
            await pilot.click("#view")
            await settle(app, pilot)
            self.assertIn("+from the agent", str(dialog.query_one("#changes").render()))
            dialog.query_one("#message").value = "add b"
            for button, answer in (("#commit", "#commit"), ("#apply", "#merge")):
                await pilot.click(button)
                await settle(app, pilot)
                app.screen.query_one(answer).press()
                await settle(app, pilot)
        self.drive(steps)
        self.assertEqual((self.repo / "b.txt").read_text(), "from the agent\n")
        self.assertIn("add b", self.git(self.repo, "log", "--format=%s"))

    def test_the_result_is_shown_even_if_the_window_was_closed(self):
        self.commit(self.clone, "b.txt", "two\n", "add b")

        async def steps(app, pilot):
            for screen in (tui_git.Changes(self.folder), tui_git.Keep(NAME, self.folder)):
                app.push_screen(screen)
                for _ in range(200):  # its first look at the clone
                    await pilot.pause(0.05)
                    if screen.is_attached and not screen.busy:
                        break
                for fails in (True, False):
                    said, seen, go = [], [], threading.Event()

                    def action(folder, name):
                        go.wait(10)
                        if fails:
                            raise ValueError("not merged")

                    with patch.object(app, "say", lambda text, severity="information": said.append((text, severity))):
                        screen.work(action, seen.append, lambda _: "merged")
                        if screen.is_attached:
                            screen.dismiss(None)
                            await pilot.pause()
                        self.assertFalse(screen.is_attached)
                        go.set()
                        for _ in range(200):
                            await pilot.pause(0.05)
                            if not screen.busy:
                                break
                    self.assertEqual(said, [("not merged", "error") if fails else ("merged", "information")])
                    self.assertEqual(seen, [])
        self.drive(steps)

    def test_a_cut_diff_says_so(self):
        self.assertEqual(tui_git.cut("short"), "short")
        self.assertIn("cut here", tui_git.cut("x" * (tui_git.SHOWN + 1)))

class Guided(CloneCase):
    def everything(self):
        self.commit(self.clone, "b.txt", "two\n", "add b")
        self.write(self.clone, "c.txt", "three\n")
        shown = gitflow.review(self.folder, NAME, "all")
        self.assertEqual([path for _, path, _ in shown["files"]], ["b.txt", "c.txt"])
        return shown

    def test_keep_takes_commits_and_uncommitted_work(self):
        self.assertTrue(gitflow.keep(self.folder, NAME, self.everything()))
        self.assertEqual((self.repo / "c.txt").read_text(), "three\n")
        self.assertEqual(self.git(self.clone, "status", "--porcelain"), "")

    def test_keep_commits_nothing_if_your_files_are_not_saved(self):
        shown = self.everything()
        before = self.git(self.clone, "rev-parse", "HEAD")
        self.write(self.repo, "a.txt", "unsaved\n")
        with self.assertRaisesRegex(ValueError, "uncommitted"):
            gitflow.keep(self.folder, NAME, shown)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), before)

    def test_throw_away_keeps_a_copy_and_nothing_comes_back(self):
        self.everything()
        self.command("diff")
        ref = gitflow.throw_away(self.folder, NAME)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.git(self.repo, "rev-parse", "HEAD"))
        self.assertFalse((self.clone / "c.txt").exists())
        self.assertEqual(self.git(self.repo, "show", f"{ref}:b.txt"), "two")
        self.assertIsNone(gitflow.plan_apply(self.folder, NAME))

    def test_discarded_work_is_not_committed_later(self):
        self.write(self.clone, "bad.txt", "bad\n")
        self.command("diff", "--uncommitted")
        self.command("discard", "--yes")
        self.write(self.clone, "good.txt", "good\n")
        self.command("commit", "-m", "good", "--yes")
        self.assertEqual(self.git(self.clone, "show", "--name-only", "--format=", "HEAD"), "good.txt")

@unittest.skipUnless(HAS_TEXTUAL, "Textual is not installed")
class GuidedScreen(CloneCase):
    drive = Screen.drive

    def test_the_buttons_fit_a_small_terminal(self):
        record = {"name": NAME, "agent": "opencode", "box": {"folders": []}}
        manifest = {"id": "x", "started": 1, "resources": [record], "project": self.folder, "state": "running"}

        async def main():
            app = tui.Lab()
            async with app.run_test(size=(80, 24)) as pilot:
                app.poll_lab = lambda: None
                app.manifests = [manifest]
                home = tui_guided.Home()
                home.can_reach = lambda: False
                app.push_screen(home)
                await pilot.pause()
                for button in home.query("Button"):
                    if button.display and button.parent.display:
                        self.assertTrue(home.region.contains_region(button.region), (button.id, button.region))
                await app.workers.wait_for_complete()
        asyncio.run(main())

    def test_changes_then_keep(self):
        self.write(self.clone, "b.txt", "from the assistant\n")

        async def settle(app, pilot):
            for _ in range(3):
                await app.workers.wait_for_complete()
                await pilot.pause()

        async def steps(app, pilot):
            app.push_screen(tui_guided.Home())
            await settle(app, pilot)
            self.assertTrue(app.screen.query_one("#review").display)
            await pilot.click("#review")
            await settle(app, pilot)
            self.assertIsInstance(app.screen, tui_git.Keep)
            await pilot.click("#keep")
            await settle(app, pilot)
            app.screen.query_one("#keep").press()
            await settle(app, pilot)
        self.drive(steps)
        self.assertEqual((self.repo / "b.txt").read_text(), "from the assistant\n")
