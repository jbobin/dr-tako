import contextlib
import datetime
import io
import json
import unittest

from agentlab import cli
from agentlab import doctor
from agentlab import images
from agentlab import sandboxes
from agentlab import session
from agentlab import settings
from test_lab import Session, newest, result

def reference(agent, version):
    return f"docker.io/sbx/{agent}@sha256:{version * 64}"

class Cached(Session):
    """Inherits Session's fakes; only its own tests run."""
    def setUp(self):
        super().setUp()
        self.published, self.made, plain = "a", {}, self.fake.cli

        def sbx(*args, **kwargs):
            if args[:2] == ("sbx", "create"):
                what, name = args[2], args[args.index("--name") + 1]
                self.made[name] = what if "@" in what else reference(what, self.published)
            if args[:2] == ("sbx", "inspect"):
                self.fake.calls.append(args)
                return result(json.dumps({"kits": [self.made[args[2]]]}))
            return plain(*args, **kwargs)
        sandboxes.cli = sbx  # restored by LabCase's patcher

    def created(self):
        return [call[2:] for call in self.fake.calls if call[:2] == ("sbx", "create")]

    def run_once(self):
        with contextlib.redirect_stdout(io.StringIO()):
            session.start("claude", terminals=False, browser=False)
        name = newest()["resources"][0]["name"]
        with contextlib.redirect_stdout(io.StringIO()):
            session.stop(remove=True)
        return name

    def test_the_first_sandbox_is_recorded_and_the_next_ones_use_it(self):
        first_name = self.run_once()
        self.published = "b"  # Docker publishes a newer kit
        second_name = self.run_once()
        first, second = self.created()
        self.assertEqual((first[0], second[0]), ("claude", reference("claude", "a")))
        self.assertEqual(second[second.index("--pull") + 1], "missing")
        self.assertEqual(first_name, second_name)  # pinning does not change which sandbox is used

    def test_update_moves_the_pin_and_removes_its_sandbox(self):
        self.run_once()
        self.published = "b"
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["update"])
        self.assertEqual(images.reference("claude"), reference("claude", "b"))
        temporary = self.created()[-1]
        self.assertEqual(temporary[0], "claude")  # from the tag, not from the pin
        name = temporary[temporary.index("--name") + 1]
        self.assertIn(("sbx", "rm", "--force", name), self.fake.calls)
        self.assertNotIn(name, self.fake.states)

    def test_a_failed_update_keeps_the_old_image(self):
        self.run_once()
        self.fake.fail_create = "claude"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.main(["update"])
        self.assertEqual(images.reference("claude"), reference("claude", "a"))

    def test_a_custom_image_is_not_pinned(self):
        self.document["sandboxes"]["claude"]["image"] = "myteam/tools:1"
        settings.save(self.document)
        self.run_once()
        self.assertIsNone(images.reference("claude"))

    def test_old_images_are_reported(self):
        self.run_once()
        self.assertEqual(images.old(), [])
        later = datetime.date.today() + datetime.timedelta(days=31)
        self.assertEqual(images.old(later), ["claude"])
        images.save("claude", reference("claude", "a"), datetime.date.today() - datetime.timedelta(days=40))
        (state, text), = doctor.image_checks()
        self.assertEqual(state, "warn")
        self.assertIn("agentlab update", text)

    def test_a_damaged_record_is_ignored(self):
        images.path().parent.mkdir(parents=True, exist_ok=True)
        for text in ("nonsense", "[1]", '{"claude": {"reference": "--evil", "date": "2026-01-01"}}',
                     '{"claude": {"reference": 3}}'):
            images.path().write_text(text)
            self.assertIsNone(images.reference("claude"))
            self.assertEqual(images.old(), [])

def load_tests(loader, tests, pattern):
    # Session's own tests already run in test_lab.
    return unittest.TestSuite(Cached(n) for n in vars(Cached) if n.startswith("test_"))
