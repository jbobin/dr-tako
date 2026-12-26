"""A folder of skills copied into a sandbox, with a fake `sbx` that keeps what was copied."""
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import test_lab  # puts the source folder on sys.path
from dr_tako import assistant, cli, configure, guided, sandboxes, session, settings, skills

class SkillsCase(test_lab.LabCase):
    def setUp(self):
        super().setUp()
        for target, name, value in (
                (session, "preflight", lambda *a: None), (session, "compose_runner", lambda grafana: self.fake.compose),
                (session, "start_netwatch", lambda session_id: None)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.folder = (self.tmp / "my-skills").resolve()
        self.skill("review")
        self.inside = self.tmp / "vm"  # stands for the sandbox's file system
        plain = sandboxes.cli

        def fake(*args, **kwargs):
            local = lambda path: self.inside / path.split(":", 1)[-1].lstrip("/")
            if args[:2] == ("sbx", "cp"):
                self.fake.calls.append(args)
                shutil.copytree(args[2], local(args[3]) / Path(args[2]).name)
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[:2] == ("sbx", "exec"):
                command = args[3:]
                if command[0] in ("printenv", "id", "test", "rm", "mkdir", "sudo"):
                    self.fake.calls.append(args)
                    out, code = "", 0
                    if command[0] == "printenv":
                        out = "/home/agent\n"
                    elif command[0] == "id":
                        out = "1000\n"
                    elif command[0] == "test":
                        code = 0 if local(command[2]).exists() else 1
                    elif command[0] == "rm":
                        shutil.rmtree(local(command[3]), ignore_errors=True)
                    elif command[0] == "mkdir":
                        local(command[2]).mkdir(parents=True, exist_ok=True)
                    return subprocess.CompletedProcess(args, code, out, "")
            return plain(*args, **kwargs)
        patcher = patch.object(sandboxes, "cli", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def skill(self, name, text="---\nname: x\ndescription: y\n---\nbody\n"):
        (self.folder / name).mkdir(parents=True, exist_ok=True)
        (self.folder / name / "SKILL.md").write_text(text)
        return self.folder / name

    def run_agent(self, agent="claude", folder=None, **options):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            manifest = session.start(agent, terminals=False, browser=False,
                                     skills=str(folder or self.folder), **options)
        return manifest, out.getvalue()

    def stop(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            session.stop()

    def copied(self, where=".claude/skills"):
        top = self.inside / "home" / "agent" / where
        return sorted(p.name for p in top.iterdir()) if top.exists() else []

class Loading(SkillsCase):
    def test_each_agent_gets_them_where_it_looks(self):
        for agent, where in (("claude", ".claude/skills"), ("codex", ".agents/skills"),
                             ("opencode", ".agents/skills")):
            with self.subTest(agent):
                shutil.rmtree(self.inside, ignore_errors=True)
                _, out = self.run_agent(agent)
                self.assertEqual(self.copied(where), ["review"])
                self.assertIn("Skills copied from", out)
                self.assertIn("given a copy of", out)
                self.stop()

    def test_the_folder_follows_and_the_sandbox_stays(self):
        first, _ = self.run_agent()
        self.stop()
        name = first["resources"][0]["name"]
        (self.inside / "home/agent/.claude/skills/theirs").mkdir()
        shutil.rmtree(self.folder / "review")
        self.skill("theirs")
        self.skill("new")
        second, out = self.run_agent()
        self.assertEqual(second["resources"][0]["name"], name)
        self.assertEqual(self.copied(), ["new", "theirs"])
        self.assertIn("already has a skill called theirs", out)
        self.stop()
        with contextlib.redirect_stdout(io.StringIO()):  # no folder any more: the copies go, the others stay
            session.start("claude", terminals=False, browser=False)
        self.assertEqual(self.copied(), ["theirs"])

    def test_the_setting_loads_them_without_a_flag(self):
        self.document["sandboxes"]["codex"]["skills"] = str(self.folder)
        self.document["sandboxes"]["shell"]["skills"] = str(self.folder)
        settings.save(self.document)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            session.start("codex", terminals=False, browser=False)
        self.assertEqual(self.copied(".agents/skills"), ["review"])
        self.stop()
        with contextlib.redirect_stdout(out):
            session.start("shell", terminals=False, browser=False)
        self.assertIn("Skills are not copied for shell", out.getvalue())

    def test_the_flag_is_kept_for_a_restart(self):
        manifest, _ = self.run_agent()
        made = session.origins()[manifest["resources"][0]["name"]]
        self.assertIn(f"--skills {self.folder}", session.command_for(made))
        with self.assertRaisesRegex(ValueError, "not shell"):
            self.run_agent("shell")
        with patch.object(session, "start") as start, patch.object(session, "approvals_here"):
            cli.main(["run", "claude", "--skills", "~/x"])
        self.assertEqual(start.call_args.kwargs["skills"], os.path.expanduser("~/x"))

    def test_the_guided_restart_keeps_them(self):
        project = (self.tmp / "project").resolve()
        project.mkdir()
        manifest, _ = self.run_agent("claude", project=str(project), share="rw")
        _, _, again = guided.switch(manifest, settings.load())
        self.assertEqual(again[again.index("--skills") + 1], str(self.folder))

    def test_a_bad_folder_starts_nothing(self):
        for folder, words in ((self.tmp / "nowhere", "existing"), (self.folder / "review", "is one skill")):
            with self.assertRaisesRegex(ValueError, words):
                self.run_agent(folder=folder)
        (self.tmp / "key").write_text("secret")
        (self.folder / "review" / "key").symlink_to(self.tmp / "key")
        with self.assertRaisesRegex(ValueError, "link"):
            self.run_agent()
        self.assertFalse([c for c in self.fake.calls if c[:2] == ("sbx", "create")])

class Reading(SkillsCase):
    def test_what_is_copied(self):
        self.skill("bare", "no header\n")
        (self.folder / "notes").mkdir()
        (self.folder / "review" / ".env").write_text("secret")
        (self.folder / "review" / "run.sh").write_text("#!/bin/sh\n")
        (self.folder / "review" / "run.sh").chmod(0o700)
        kept = (self.tmp / "elsewhere").resolve()
        shutil.copytree(self.folder / "review", kept)
        (self.folder / "linked").symlink_to(kept)
        found, notes = skills.read(str(self.folder), "codex")
        self.assertEqual(sorted(found), ["bare", "linked", "review"])
        self.assertEqual(sorted((str(path), mode) for path, _, mode in found["review"]),
                         [("SKILL.md", 0o644), ("run.sh", 0o755)])
        self.assertTrue(any("notes" in note for note in notes))
        self.assertTrue(any("bare/SKILL.md" in note for note in notes))

    def test_limits_and_the_lab_data(self):
        with patch.object(skills, "MAX_BYTES", 5), self.assertRaisesRegex(ValueError, "more than"):
            skills.read(str(self.folder), "claude")
        data = self.tmp / "data"
        (data / "secrets").mkdir(parents=True, exist_ok=True)
        (data / "secrets" / "SKILL.md").write_text("x")
        (self.folder / "sly").symlink_to(data / "secrets")
        with self.assertRaisesRegex(ValueError, "data folder"):
            skills.read(str(self.folder), "claude")

    def test_only_you_name_the_folder(self):
        self.assertNotIn("sandboxes.claude.skills", assistant.editable(self.document, True))
        self.assertNotIn("sandboxes.claude.skills", configure.PROJECT_PATHS)
        with self.assertRaises(ValueError):
            settings.validate_sandbox("claude", dict(self.document["sandboxes"]["claude"], skills="relative"), {})
