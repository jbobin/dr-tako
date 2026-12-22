"""The full-screen interface: sessions, approvals and sandboxes on one screen.

Reading the lab and answering requests call the same functions as the commands. Anything slow (start, stop, delete,
doctor) runs the `agentlab` command itself as a child process, and its output is shown here."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

from rich.text import Text
from textual import work
from textual.app import App, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Log, Select, Static

from agentlab import desktop
from agentlab import lab
from agentlab import paths
from agentlab import sandboxes
from agentlab import session
from agentlab import settings

ARM_DELAY = 0.8  # seconds before a request dialog listens: keys typed earlier must not decide it
# Without a lab.json that works, or with sbx unwell, the screen says so and stays open.
PROBLEMS = (ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError)

def clean(value):
    """Text from agents, folder names and programs: nothing in it may act on the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(value))

def command(*args):
    """The `agentlab` command. -I: it is run from folders an agent can write to, and must not import from them."""
    return [sys.executable, "-I", "-u", "-m", "agentlab.cli", *args]

def child_environment():
    return {**os.environ, "AGENTLAB_HOME": str(paths.HOME)}

def spawn(args, cwd, output):
    """Run a lab command that goes on even if this screen closes: it writes to a file, not to us."""
    return subprocess.Popen(command(*args), cwd=cwd, env=child_environment(), stdin=subprocess.DEVNULL,
                            stdout=output, stderr=subprocess.STDOUT, start_new_session=True)

def run_args(agent, share, model, network):
    flags = {"rw": [], "ro": ["--ro"], "clone": ["--clone"], "none": ["--no-folder"]}[share]
    return ["run", agent, *flags, *(["--model", model] if model else []), *(["--network", network] if network else [])]

def fill(table, rows):
    """Show `rows` of (key, cells), keeping the highlighted one. Nothing is redrawn if nothing changed."""
    rows = [(key, [clean(cell) for cell in cells]) for key, cells in rows]
    if getattr(table, "shown", None) == rows:
        return
    selected = key_of(table)
    table.clear()
    for key, cells in rows:
        table.add_row(*map(Text, cells), key=key)
    table.shown = rows
    keys = [key for key, _ in rows]
    if selected in keys and table.show_cursor:  # a list without a cursor stays at its top
        table.move_cursor(row=keys.index(selected))

def key_of(table):
    """The key of the highlighted row, or None."""
    shown = getattr(table, "shown", None)
    return shown[table.cursor_row][0] if shown and 0 <= table.cursor_row < len(shown) else None

def make_table(ident, title, *columns):
    table = DataTable(id=ident, cursor_type="row")
    table.add_columns(*columns)
    table.border_title = title
    return table

# --- dialogs ----------------------------------------------------------------

class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

class Choice(Dialog):
    """A question with one button per answer. The first button, which has the focus, changes nothing."""
    def __init__(self, question, *answers):
        super().__init__()
        self.question, self.answers = question, answers

    def compose(self):
        with Vertical(classes="box"):
            yield Static(clean_lines(self.question), markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                for ident, label in self.answers:
                    yield Button(label, id=ident, variant="warning")

    def on_button_pressed(self, event):
        self.dismiss(None if event.button.id == "cancel" else event.button.id)

def clean_lines(text):
    return "\n".join(map(clean, text.split("\n")))

class Review(Dialog):
    """One waiting request in full. It answers for exactly the request it shows."""
    BINDINGS = [Binding("escape", "dismiss(None)", "Skip"), Binding("y", "decide(True)", "Approve"),
                Binding("n", "decide(False)", "Deny")]

    def __init__(self, request, folder):
        super().__init__()
        self.request, self.folder, self.armed = request, folder, False

    def compose(self):
        row = self.request
        where = f" in {self.folder}" if self.folder else ""
        with Vertical(classes="box"):
            yield Static(clean_lines(f"{row['agent'] or 'unknown agent'}{where} asks for {row['tool']}  (id {row['id']}, "
                                     f"expires in {remaining(row)}s)\nThis call runs on your computer."), markup=False)
            with VerticalScroll(classes="arguments"):
                # json.dumps escapes control characters, so arguments cannot rewrite the screen.
                yield Static(json.dumps(row["args"], indent=2), markup=False, id="arguments")
            with Horizontal(classes="buttons"):
                yield Button("Skip (Esc)", id="skip")
                yield Button("Deny (n)", id="deny", disabled=True)
                yield Button("Approve (y)", id="approve", variant="warning", disabled=True)

    def on_mount(self):
        self.query_one("#skip").focus()
        self.set_timer(ARM_DELAY, self.arm)

    def arm(self):
        self.armed = True
        for button in self.query("#deny, #approve"):
            button.disabled = False

    def action_decide(self, approve):
        if self.armed:
            self.dismiss(approve)

    def on_button_pressed(self, event):
        if event.button.id == "skip":
            self.dismiss(None)
        else:
            self.action_decide(event.button.id == "approve")

def remaining(row):
    return max(0, int(row["expires_at"] - time.time()))

class NewSession(Dialog):
    def compose(self):
        def choose(ident, label, options):
            yield Label(label)
            yield Select(options, value=options[0][1], allow_blank=False, id=ident)

        agents = sorted(settings.AGENTS, key=lambda agent: agent != session.DEFAULT_AGENT)
        with Vertical(classes="box"):
            with VerticalScroll():
                yield from choose("agent", "Agent", [(agent, agent) for agent in agents])
                yield Label("Folder")
                yield Input(os.getcwd(), id="folder")
                yield from choose("share", "Sharing the folder",
                                  [("read and write (the agent can change your files)", "rw"), ("read only", "ro"),
                                   ("private clone of the Git repository", "clone"), ("not shared", "none")])
                yield from choose("model", "Model",
                                  [("as set in lab.json", ""), *((name, name) for name in session.MODELS)])
                yield from choose("network", "Network",
                                  [("as set in lab.json", ""), ("only what the model needs", "provider"),
                                   ("all the kit's hosts", "all")])
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Start", id="start", variant="primary")

    def on_button_pressed(self, event):
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        folder = Path(self.query_one("#folder", Input).value.strip()).expanduser()
        if not folder.is_absolute() or not folder.is_dir():
            self.app.say("Give the full path of an existing folder.", "error")
            return
        values = [self.query_one(f"#{ident}", Select).value for ident in ("agent", "share", "model", "network")]
        self.dismiss((run_args(*values), str(folder)))

class Sandboxes(Dialog):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close"), Binding("d", "delete", "Delete"),
                Binding("p", "prune", "Prune old ones")]

    def compose(self):
        with Vertical(classes="box wide"):
            yield Static("Sandboxes of the lab.  d: delete the highlighted one   p: delete the unused ones   Esc: close",
                         markup=False)
            yield make_table("boxes", "Sandboxes", "sandbox", "agent", "state", "used by")

    def on_mount(self):
        self.table = self.query_one("#boxes", DataTable)
        self.table.focus()
        self.load()

    @work(thread=True)
    def load(self):
        try:
            rows = session.sandbox_rows()
        except PROBLEMS as error:
            self.app.call_from_thread(self.app.say, f"Cannot list sandboxes: {error}", "error")
            return
        self.app.call_from_thread(fill, self.table, [(r["name"], [r["name"], r["agent"], r["state"], r["use"]])
                                                     for r in rows])

    def action_delete(self):
        name = key_of(self.table)
        if not name:
            return

        def answered(answer):
            if answer:
                self.dismiss(["sandboxes", "rm", name])
        self.app.push_screen(Choice(f"Delete {name}?\nThe work inside it is lost, including commits of a clone that "
                                    "were not fetched.", ("delete", "Delete")), answered)

    def action_prune(self):
        def answered(answer):
            if answer:
                self.dismiss(["sandboxes", "prune", "--yes"])
        self.app.push_screen(Choice("Delete every sandbox that no session runs and no settings use any more?\n"
                                    "The work inside them is lost. Commits of clones are fetched first.",
                                    ("prune", "Delete them")), answered)

# --- the screen -------------------------------------------------------------

class Lab(App):
    TITLE = "Agent Lab"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    DataTable { height: 1fr; border: round $primary; }
    #sessions { height: 7; }
    #requests { height: 8; }
    Log { height: 1fr; border: round $primary; }
    #status { padding: 0 1; }
    #status.halted { background: $error; }
    Dialog { align: center middle; }
    .box { width: 80; max-width: 95%; height: auto; max-height: 90%; border: thick $primary; background: $surface;
           padding: 1 2; }
    .wide { width: 95%; height: 80%; }
    .box VerticalScroll { height: auto; max-height: 50vh; }
    .box .arguments { max-height: 30vh; margin: 1 0; border: round $secondary; }
    .buttons { height: auto; align-horizontal: right; margin-top: 1; }
    .buttons Button { margin-left: 2; }
    """
    BINDINGS = [Binding("n", "new", "New"), Binding("a", "attach", "Attach"), Binding("s", "stop", "Stop"),
                Binding("r", "review", "Review"), Binding("h", "halt", "Halt/Resume"),
                Binding("b", "sandboxes", "Sandboxes"), Binding("g", "grafana", "Grafana"),
                Binding("d", "doctor", "Doctor"), Binding("q", "quit", "Quit")]

    def __init__(self):
        super().__init__()
        self.manifests, self.pending, self.folders, self.states = [], {}, {}, {}
        self.seen, self.job, self.problem = set(), None, None

    def compose(self):
        yield Header()
        yield Static(id="status", markup=False)
        yield make_table("sessions", "Sessions", "agent", "folder", "sandbox", "state")
        yield make_table("requests", "Waiting requests (r: review)", "agent", "tool", "folder", "expires in")
        yield make_table("events", "Recent events", "time", "actor", "action", "detail")
        output = Log(id="output")
        output.border_title = "Output"
        yield output
        yield Footer()

    def on_mount(self):
        # Kept: while a dialog is open, queries search the dialog.
        self.status = self.query_one("#status", Static)
        self.sessions_table, self.requests_table, self.events_table = (
            self.query_one(f"#{name}", DataTable) for name in ("sessions", "requests", "events"))
        self.output = self.query_one(Log)
        self.events_table.show_cursor = False
        self.sessions_table.focus()
        self.poll_lab()
        self.poll_sandboxes()
        self.set_interval(1.0, self.poll_lab)
        self.set_interval(5.0, self.poll_sandboxes)
        self.set_interval(0.3, self.poll_job)

    def say(self, message, severity="information"):
        self.notify(clean(message), severity=severity, markup=False)

    # --- reading the lab ----------------------------------------------------

    def poll_lab(self):
        try:
            data, manifests = lab.snapshot(), session.sessions()
            self.folders = lab.running()
        except PROBLEMS as error:
            self.status.update(clean(f"Cannot read the lab: {error}"))
            return
        self.manifests = [m for m in manifests if m]
        self.pending = {row["id"]: row for row in data["pending"]}
        halted = data["state"]["halted"]
        busy = "   working…" if self.job else ""
        self.status.update(f"Tool calls: {'HALTED' if halted else 'ACTIVE'}   "
                           f"Waiting requests: {len(self.pending)}{busy}")
        self.status.set_class(bool(halted), "halted")
        fill(self.sessions_table, [self.session_row(m) for m in self.manifests])
        fill(self.requests_table, [
            (row["id"], [row["agent"] or "?", row["tool"], self.folders.get(row["session"]) or "",
                         f"{remaining(row)}s"]) for row in data["pending"]])
        fill(self.events_table, [
            (str(row["id"]), [time.strftime("%H:%M:%S", time.localtime(row["time"])), row["actor"], row["action"],
                              json.dumps(row["detail"])[:200]]) for row in data["events"]])
        for ident, row in self.pending.items():
            if ident not in self.seen:
                self.seen.add(ident)
                self.announce(row)

    def session_row(self, manifest):
        resources = manifest["resources"]
        name = resources[0]["name"] if resources else ""
        state = "stop incomplete" if manifest.get("stopping") else self.states.get(name, "?" if name else "starting")
        return manifest["id"], [", ".join(r["agent"] for r in resources), manifest.get("project") or "no folder",
                                name, state]

    def announce(self, row):
        self.bell()
        folder = self.folders.get(row["session"])
        message = (f"{row['agent'] or 'An agent'}{f' in {os.path.basename(folder)}' if folder else ''}"
                   f" asks for {row['tool']}")
        self.say(f"Approval needed: {message}. Press r.", "warning")
        self.run_worker(lambda: desktop.notify("Approval needed", message), thread=True)

    @work(thread=True, exclusive=True, group="states")
    def poll_sandboxes(self):
        """`sbx ls` can take a while, so it is not part of the fast refresh."""
        try:
            self.states = sandboxes.states()
        except PROBLEMS as error:
            self.states = {}
            if str(error) != self.problem:  # once, not every few seconds
                self.problem = str(error)
                self.call_from_thread(self.say, f"Cannot ask sbx for sandbox states: {error}", "error")

    # --- commands run as child processes ------------------------------------

    def start_job(self, args, cwd=None):
        if self.job:
            self.say("Wait for the current operation to finish.", "warning")
            return
        try:
            paths.RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
            handle, log = tempfile.mkstemp(prefix="tui-", suffix=".log", dir=paths.RUN)
            with os.fdopen(handle, "w") as output:
                process = spawn(args, cwd or os.getcwd(), output)
        except OSError as error:
            self.say(f"Could not run: {error}", "error")
            return
        self.output.write_line(clean(f"$ agentlab {' '.join(args)}"))
        self.job = {"process": process, "log": Path(log), "read": 0, "name": args[0]}

    def poll_job(self):
        if not self.job:
            return
        process, log = self.job["process"], self.job["log"]
        code = process.poll()  # before reading, so nothing written last is missed
        with open(log, "rb") as file:
            file.seek(self.job["read"])
            chunk = file.read()
        if code is None:
            chunk = chunk[:chunk.rfind(b"\n") + 1]  # whole lines only
        self.job["read"] += len(chunk)
        for line in chunk.decode("utf-8", "replace").splitlines():
            self.output.write_line(clean(line))
        if code is None:
            return
        name, self.job = self.job["name"], None
        log.unlink(missing_ok=True)
        if code:
            self.say(f"`agentlab {name}` failed: see Output.", "error")
        else:
            self.say(f"`agentlab {name}` finished.")
        self.poll_lab()
        self.poll_sandboxes()

    # --- actions ------------------------------------------------------------

    def check_action(self, action, parameters):
        """The keys of this screen do nothing under a dialog."""
        return action == "quit" or not isinstance(self.screen, ModalScreen)

    async def action_quit(self):
        if self.job:
            self.say("An operation is still running. Quit when it has finished.", "warning")
            return
        running = len(self.manifests)
        self.exit(message=f"{running} session(s) still running. `agentlab stop --all` stops them." if running else None)

    def action_new(self):
        def answered(answer):
            if not answer:
                return
            args, folder = answer
            if (paths.HOME / "choose-model").exists() and not self.in_terminal(command("setup")):
                return
            self.start_job(args, folder)
        self.push_screen(NewSession(), answered)

    def in_terminal(self, argv):
        """Hand the terminal to a command, then come back."""
        try:
            with self.suspend():
                subprocess.run(argv, cwd=paths.SOURCE, env=child_environment(), check=True)
        except (SuspendNotSupported, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
            self.say(f"Could not run in this terminal: {error}", "error")
            return False
        return True

    def selected_session(self):
        ident = key_of(self.sessions_table)
        found = next((m for m in self.manifests if m["id"] == ident), None)
        if not found:
            self.say("No session selected.", "warning")
        return found

    def action_attach(self):
        manifest = self.selected_session()
        if not manifest or not manifest["resources"]:
            return
        record = manifest["resources"][0]
        args = ("attach", record["agent"], "--session", manifest["id"])
        try:
            opened = session.open_terminal(f"attach-{record['name']}", "-m", "agentlab.cli", *args)
        except (OSError, subprocess.SubprocessError):
            opened = False
        if not opened:
            self.in_terminal(command(*args))

    def action_stop(self):
        manifest = self.selected_session()
        if not manifest:
            return

        def answered(answer):
            if answer:
                self.start_job(["stop", "--session", manifest["id"], *(["--remove"] if answer == "remove" else [])])
        self.push_screen(Choice(f"Stop {session.describe(manifest)}?\n"
                                "Deleting the sandbox also deletes the work inside it.",
                                ("stop", "Stop"), ("remove", "Stop and delete sandbox")), answered)

    def action_review(self):
        ident = key_of(self.requests_table)
        row = self.pending.get(ident)
        if not row:
            self.say("No request is waiting.")
            return

        def answered(approve):
            if approve is None:
                return
            try:
                self.say(f"Request {row['id']}: {lab.decide(row['id'], approve)}")
            except PROBLEMS as error:
                self.say(error, "error")
            self.poll_lab()
        self.push_screen(Review(row, self.folders.get(row["session"])), answered)

    def on_data_table_row_selected(self, event):
        if event.data_table is getattr(self, "requests_table", None):
            self.action_review()

    def action_halt(self):
        def change(action):
            try:
                action()
            except PROBLEMS as error:
                self.say(error, "error")
            self.poll_lab()

        try:
            halted = lab.halted()
        except PROBLEMS as error:
            self.say(error, "error")
            return
        if not halted:
            change(lab.halt)  # an emergency stop: no question first
            self.say("Tool calls halted; waiting requests cancelled.", "warning")
            return

        def answered(answer):
            if answer:
                change(lab.resume)
        self.push_screen(Choice("Allow tool calls again?", ("resume", "Resume")), answered)

    def action_sandboxes(self):
        def answered(args):
            if args:
                self.start_job(args)
        self.push_screen(Sandboxes(), answered)

    def action_grafana(self):
        # Only the address of a Grafana the lab started: you type its password there.
        manifest = next((m for m in self.manifests if m["monitoring"]), None)
        if not manifest:
            self.say("Grafana runs only while a session with monitoring does.", "warning")
            return
        url = f"http://127.0.0.1:{manifest['grafana']['port']}/d/agentlab-supervision"
        desktop.open_browser(url)
        self.say(f"{url}  (user admin, password in {paths.HOME / 'grafana-password'})")

    def action_doctor(self):
        self.start_job(["doctor"])

def run():
    message = Lab().run()
    if message:
        print(message)
