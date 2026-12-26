"""What an agent changed among the files Git acts on by itself, in a folder shared read and write."""
import contextlib
import io
import os
from pathlib import Path
import subprocess

import test_lab  # puts the source folder on sys.path
from dr_tako import gitguard, lab, session

class GuardCase(test_lab.LabCase):
    def setUp(self):
        super().setUp()
        self.repo = (self.tmp / "repo").resolve()
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=a", "-c", "user.email=a@example.com", *args],
                       check=True, capture_output=True)

    def config(self, text):
        with open(self.repo / ".git" / "config", "a") as file:
            file.write(text)

class Looking(GuardCase):
    def after(self, action):
        before = gitguard.look(self.repo)
        action()
        return gitguard.changes(self.repo, before)

    def test_ordinary_work_is_not_reported(self):
        def work():
            (self.repo / "a.txt").write_text("x")
            self.git("add", "a.txt")
            self.git("commit", "-qm", "x")
            self.git("checkout", "-qb", "other")
        self.assertEqual(self.after(work), ([], []))

    def test_configuration_and_hooks(self):
        def attack():
            self.config("[core]\n\tfsmonitor = /tmp/evil\n")
            (self.repo / ".git" / "hooks" / "pre-commit").write_text("evil")
        paths, lines = self.after(attack)
        self.assertEqual(paths, [".git/config", ".git/hooks/pre-commit"])
        self.assertEqual(lines, ["fsmonitor = /tmp/evil"])

    def test_the_configured_hooks_folder(self):
        self.config("[core]\n\thooksPath = .husky/_\n")
        (self.repo / ".husky" / "_").mkdir(parents=True)
        (self.repo / ".husky" / "pre-commit").write_text("npm test")
        paths, _ = self.after(lambda: (self.repo / ".husky" / "pre-commit").write_text("evil"))
        self.assertEqual(paths, [".husky/pre-commit"])

    def test_git_moved_elsewhere_or_made_new(self):
        def move():
            os.rename(self.repo / ".git", self.repo / "elsewhere")
            (self.repo / ".git").write_text("gitdir: elsewhere\n")
        self.assertIn(".git", self.after(move)[0])
        (self.repo / "inner").mkdir()
        self.assertIn("inner/.git/config", self.after(
            lambda: subprocess.run(["git", "init", "-q", str(self.repo / "inner")], check=True))[0])

    def test_links_and_pipes_are_not_read(self):
        secret = self.tmp / "secret"
        secret.write_text("TOKEN")
        def swap():
            (self.repo / ".git" / "config").unlink()
            (self.repo / ".git" / "config").symlink_to(secret)
            os.mkfifo(self.repo / ".git" / "hooks" / "post-checkout")  # reading it would wait for ever
        paths, lines = self.after(swap)
        self.assertEqual(paths, [".git/config", ".git/hooks/post-checkout"])
        self.assertEqual(lines, [])

class Sessions(GuardCase):
    def setUp(self):
        super().setUp()
        for name, value in (("preflight", lambda *a: None), ("compose_runner", lambda grafana: self.fake.compose),
                            ("start_netwatch", lambda session_id: None)):
            patcher = test_lab.patch.object(session, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, share, meanwhile):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            session.start("claude", terminals=False, browser=False, project=str(self.repo), share=share)
            meanwhile()
            report, = session.stop()
        return out.getvalue(), Path(report).read_text()

    def test_stop_says_what_changed(self):
        out, report = self.run_with("rw", lambda: self.config('[remote "x"]\n\turl = https://me:pw@example.com/x\n'))
        self.assertIn(f"{gitguard.NOTICE} in {self.repo}", out)
        self.assertIn("url = https://example.com/x", out)
        self.assertIn(".git/config", report)
        self.assertNotIn("me:pw", out + report)
        self.assertIn("git_files_changed", [e["action"] for e in lab.snapshot()["events"]])

    def test_nothing_to_say(self):
        for share, meanwhile in (("rw", lambda: None), ("ro", lambda: self.config("[a]\n\tb = c\n"))):
            out, report = self.run_with(share, meanwhile)
            self.assertNotIn(gitguard.NOTICE, out)
            self.assertIn("Git files changed during the session\n\n- none", report)

    def test_a_folder_added_while_running(self):
        added = (self.tmp / "added").resolve()
        added.mkdir()
        subprocess.run(["git", "init", "-q", str(added)], check=True)
        def meanwhile():
            session.grant("folder", f"{added}:rw")
            (added / ".git" / "hooks" / "pre-push").write_text("evil")
        self.assertIn(f"{gitguard.NOTICE} in {added}", self.run_with("ro", meanwhile)[0])
