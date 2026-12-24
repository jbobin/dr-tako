"""A rule given by the supervisor holds for the whole life of a sandbox."""
import contextlib
import io
import unittest

from test_lab import LabCase, Session, newest  # first: it puts the source folder on sys.path
from agentlab import configure, lab, session, settings

def quiet(action):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return action()

class Clones(Session):
    """Inherits Session's fakes; only its own tests run."""
    def settings_clone(self):
        """A sandbox whose clone comes from the settings, not from `--clone`."""
        repo = (self.project / "repo").resolve()
        (repo / ".git").mkdir(parents=True)
        self.document["sandboxes"]["claude"]["folders"] = [f"{repo}:clone"]
        settings.save(self.document)
        quiet(lambda: session.start("claude", terminals=False, browser=False))
        name = newest()["resources"][0]["name"]
        quiet(session.stop)
        self.fake.calls.clear()
        return name

    def fetches(self):
        return [call for call in self.fake.calls if call[0] == "git" and "fetch" in call]

    def test_rm_fetches_first(self):
        name = self.settings_clone()
        quiet(lambda: session.remove_named([name]))
        self.assertTrue(self.fetches())
        self.assertNotIn(name, session.known_sandboxes())

    def test_rm_keeps_what_it_cannot_fetch(self):
        name = self.settings_clone()
        self.fake.fail_fetch = True
        with self.assertRaises(SystemExit):
            quiet(lambda: session.remove_named([name]))
        self.assertIn(name, self.fake.states)
        self.assertIn(name, session.known_sandboxes())

    def test_prune_keeps_it_after_the_settings_changed(self):
        name = self.settings_clone()
        self.document["sandboxes"]["claude"]["folders"] = []
        settings.save(self.document)
        self.fake.fail_fetch = True
        with self.assertRaises(SystemExit):
            quiet(lambda: session.prune(yes=True))
        self.assertIn(name, self.fake.states)

    def test_an_older_record_is_traced_through_the_settings(self):
        name = self.settings_clone()
        made = session.origins()
        made[name].pop("clone", None)
        session.write_json(session.RUN / "origins.json", made)
        self.fake.fail_fetch = True
        with self.assertRaises(SystemExit):
            quiet(lambda: session.remove_named([name]))
        self.assertIn(name, self.fake.states)

class Overlaps(LabCase):
    def check(self, *entries):
        box = {**self.document["sandboxes"]["claude"], "folders": list(entries)}
        settings.validate_sandbox("claude", box, self.document["servers"])

    def test_read_only_cannot_sit_inside_writable(self):
        outer = self.tmp / "outer"
        inner = outer / "mid" / "inner"
        (inner / ".git").mkdir(parents=True)
        (outer / ".git").mkdir()
        for entries in ((f"{outer}:rw", f"{inner}:ro"), (f"{inner}:ro", f"{outer}:rw"),
                        (f"{outer}:rw", f"{outer}:ro"), (f"{outer}:clone", f"{inner}:ro"),
                        (f"{inner}:clone", f"{outer}:rw"), (f"{outer}:clone", f"{inner}:rw")):
            with self.assertRaisesRegex(ValueError, "overlap", msg=entries):
                self.check(*entries)
        for entries in ((f"{outer}:ro", f"{inner}:rw"), (f"{outer}:rw", f"{inner}:rw"),
                        (f"{outer}:ro", f"{inner}:ro")):
            self.check(*entries)

class Waiting:
    """A pool whose lock is busy: `meanwhile` happens while the call waits for it."""
    def __init__(self, meanwhile=lambda: None):
        self.commands, self.meanwhile, self.sent = settings.load()["servers"], meanwhile, []

    def use(self, name, action):
        self.meanwhile()
        return action(self)

    def call(self, tool, args):
        self.sent.append(tool)
        return {"content": []}

class Dispatch(LabCase):
    def policy(self, tool, mode):
        with lab.database() as c:
            revision, policy = lab.current_policy(c)
        policy["tools"][tool] = mode
        lab.update_policy(policy, revision)

    def replace_server(self):
        self.document["servers"]["notes"]["command"].append("other")
        settings.save(self.document)

    def stopping(self):
        session.save_manifest({"id": "s", "stopping": True, "resources": [{"name": "box"}]})

    def allowed(self, meanwhile):
        pool = Waiting(meanwhile)
        result = lab.external("notes__read_note", {}, pool, "box", "claude")
        return pool.sent, result

    def approved(self, meanwhile):
        pool = Waiting()
        answer = lab.external("notes__write_note", {}, pool, "box", "claude")
        lab.decide(answer["id"], True)
        pool.meanwhile = meanwhile
        result = lab.request_status({"id": answer["id"]}, pool, "box", "claude")
        with lab.database() as c:
            status = c.execute("SELECT status FROM requests WHERE id=?", (answer["id"],)).fetchone()[0]
        return pool.sent, result, status

    def test_nothing_changes(self):
        self.assertEqual(self.allowed(lambda: None)[0], ["read_note"])
        sent, _, status = self.approved(lambda: None)
        self.assertEqual((sent, status), (["write_note"], "done"))

    def test_changes_while_an_allowed_call_waits(self):
        for meanwhile in (lab.halt, lambda: self.policy("notes__read_note", "deny"),
                          lambda: self.policy("notes__read_note", "approval"), self.replace_server, self.stopping,
                          lambda: settings.PATH.write_text("not json")):
            with self.subTest(meanwhile=meanwhile):
                self.setUp()
                sent, result = self.allowed(meanwhile)
                self.assertEqual(sent, [])
                self.assertIn("error", result)

    def test_changes_while_an_approved_call_waits(self):
        for meanwhile in (lab.halt, lambda: self.policy("notes__write_note", "deny"), self.replace_server,
                          lambda: lab.cancel_session("box")):
            with self.subTest(meanwhile=meanwhile):
                self.setUp()
                sent, _, status = self.approved(meanwhile)
                self.assertEqual((sent, status), ([], "cancelled"))

    def test_changing_a_server_cancels_what_waits_for_it(self):
        pool = Waiting()
        answer = lab.external("notes__write_note", {}, pool, "box", "claude")
        document = settings.load()
        quiet(lambda: configure.change_server("notes", None, None, settings.revision(document)))
        with self.assertRaises(ValueError):
            lab.decide(answer["id"], True)

def load_tests(loader, tests, pattern):
    # Session's own tests already run in test_lab.
    return unittest.TestSuite([*(Clones(n) for n in vars(Clones) if n.startswith("test_")),
                               *(loader.loadTestsFromTestCase(case) for case in (Overlaps, Dispatch))])
