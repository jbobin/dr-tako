"""The full-screen interface: sessions, approvals and sandboxes on one screen.

Reading the lab and answering requests call the same functions as the commands. Anything slow (start, stop, delete,
doctor) runs the `dr-tako` command itself as a child process, and its output is shown here."""
from collections import deque
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from rich.cells import cell_len
from textual import work
from textual.app import App, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Log, Select, Static

from dr_tako import gateway
from dr_tako import configure
from dr_tako import desktop
from dr_tako import gitflow
from dr_tako import gitguard
from dr_tako import guided
from dr_tako import images
from dr_tako import lab
from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import session
from dr_tako import settings
from dr_tako import tui_access
from dr_tako import tui_git
from dr_tako import tui_guided
from dr_tako.tui_widgets import (ARM_DELAY, PROBLEMS, Choice, Dialog, Logo, clean, clean_lines, fill, key_of,
                                  make_table)

def command(*args):
    """The `dr-tako` command. -I: it is run from folders an agent can write to, and must not import from them."""
    return [sys.executable, "-I", "-u", "-m", "dr_tako.cli", *args]

def child_environment():
    return {**os.environ, "DR_TAKO_HOME": str(paths.HOME)}

def spawn(args, cwd, output):
    """Run a lab command that goes on even if this screen closes: it writes to a file, not to us."""
    return subprocess.Popen(command(*args), cwd=cwd, env=child_environment(), stdin=subprocess.DEVNULL,
                            stdout=output, stderr=subprocess.STDOUT, start_new_session=True)

def run_args(agent, share, model, network):
    flags = {"default": [], "rw": ["--rw"], "ro": ["--ro"], "clone": ["--clone"], "none": ["--no-folder"]}[share]
    return ["run", agent, *flags, *(["--model", model] if model else []), *(["--network", network] if network else [])]

# --- dialogs ----------------------------------------------------------------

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
                                  [("default: as the settings say, else read and write", "default"),
                                   ("read and write (the agent can change your files)", "rw"), ("read only", "ro"),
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
        agent, _, model, _ = values

        def start():
            self.dismiss((run_args(*values), str(folder)))
        if model == "gateway" and agent not in settings.OWN_ACCOUNT_AGENTS:
            tui_access.ask_gateway(self.app, start)
        else:
            start()

class Sandboxes(Dialog):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close"), Binding("d", "delete", "Delete"),
                Binding("p", "prune", "Prune old ones"), Binding("u", "update", "Update images")]

    def compose(self):
        with Vertical(classes="box wide"):
            yield Static("d: delete the highlighted one   p: delete the unused ones   Esc: close\n"
                         "u: download newer agent images (new sandboxes otherwise use the cached ones)", markup=False)
            yield make_table("boxes", "Sandboxes", "sandbox", "agent", "state", "image", "used by")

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
        self.app.call_from_thread(fill, self.table, [(r["name"], [r["name"], r["agent"], r["state"], r["image"], r["use"]])
                                                     for r in rows])

    def action_update(self):
        self.dismiss(["update"])

    def action_delete(self):
        name = key_of(self.table)
        if not name:
            return

        def answered(answer):
            if answer:
                self.dismiss(["sandboxes", "rm", name])
        self.app.push_screen(Choice(f"Delete {name}?\nThe work inside it is lost. The commits of a clone are "
                                    "fetched first; if that fails, or it has changes not committed, it is kept.", ("delete", "Delete")), answered)

    def action_prune(self):
        def answered(answer):
            if answer:
                self.dismiss(["sandboxes", "prune", "--yes"])
        self.app.push_screen(Choice("Delete every sandbox that no session runs and no settings use any more?\n"
                                    "The work inside them is lost. Commits of clones are fetched first.",
                                    ("prune", "Delete them")), answered)

class Output(Log):
    """Textual measures new lines in a thread, which fails if the screen closes meanwhile, and takes the app with it.
    Our lines are few and short: they are measured at once."""
    def _update_size(self, updates, lines):
        if lines:
            self._update_maximum_width(updates, max(cell_len(self._process_line(line)) for line in lines))

# --- the screen -------------------------------------------------------------

BAR = (("f", "add_folder", "+ Folder"), ("w", "add_host", "+ Website"), ("x", "access", "Access"),
       ("m", "servers", "MCP"), ("e", "edit", "Settings"), ("c", "changes", "Git"))

class Lab(App):
    TITLE = "Dr.Tako"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    DataTable { height: 1fr; border: round $primary; }
    #sessions { height: 6; }
    #requests { height: 6; }
    #bar { height: 1; }
    #bar Button { min-width: 0; margin-right: 1; }
    Log { height: 1fr; border: round $primary; }
    #status { padding: 0 1; }
    #status.halted { background: $error; }
    Dialog { align: center middle; }
    .box { width: 80; max-width: 95%; height: auto; max-height: 90%; border: thick $primary; background: $surface;
           padding: 1 2; }
    .wide { width: 95%; height: 80%; }
    .box.tall { height: 100%; max-height: 100%; padding: 0 1; }
    .box VerticalScroll { height: auto; max-height: 50vh; }
    .box .tools { height: 1fr; max-height: 100%; }
    .box TextArea { height: 1fr; margin-top: 1; }
    #catalogue { height: 1fr; }
    #heading, #top { height: auto; }
    #heading > Static, #top > Static { width: 1fr; }
    #mark { margin-right: 2; }
    .page { background: $background; }
    .page .banner { width: 1fr; background: $primary; text-style: bold; content-align: center middle; }
    .page Logo { margin: 0 2; }
    .page .title { padding: 0 2; text-style: bold; }
    .page .content { height: 1fr; padding: 0 2; }
    .page #state { padding: 1 2; }
    .page #request { border: round $primary; padding: 0 1; }
    .page .buttons { padding: 0 1; margin-top: 0; }
    .page .buttons Button { min-width: 8; margin-left: 1; }
    .page .warn { color: $warning; }
    .page .fail { color: $error; }
    #examples-list { width: 30; height: 100%; }
    .box #details { height: 100%; max-height: 100%; width: 1fr; padding: 0 1; }
    .box .arguments { max-height: 30vh; margin: 1 0; border: round $secondary; }
    .buttons { height: auto; align-horizontal: right; margin-top: 1; }
    .buttons Button { margin-left: 2; }
    #reach-panel { height: 1fr; padding: 0 2; }
    #reach-panel .buttons Button { margin-left: 1; }
    """
    BINDINGS = [Binding("n", "new", "New"), Binding("a", "attach", "Attach"), Binding("s", "stop", "Stop"),
                Binding("r", "review", "Review"), Binding("h", "halt", "Halt/Resume"),
                Binding("b", "sandboxes", "Sandboxes"), Binding("g", "grafana", "Grafana"),
                Binding("d", "doctor", "Doctor"), Binding("v", "guided", "Guided view"), Binding("q", "quit", "Quit"),
                # Shown on the buttons instead: the footer has no room for them.
                *(Binding(key, action, label, show=False) for key, action, label in BAR)]

    def __init__(self, mode="expert"):
        """`mode`: "guided", "expert", or None to ask."""
        super().__init__()
        self.manifests, self.pending, self.folders, self.states = [], {}, {}, {}
        self.seen, self.job, self.problem, self.working = set(), None, None, 0
        self.mode, self.halted, self.failed, self.tail = mode, False, False, deque(maxlen=50)

    def compose(self):
        yield Header()
        with Horizontal(id="heading"):
            yield Logo(id="mark")
            yield Static(id="status", markup=False)
        yield make_table("sessions", "Sessions", "agent", "folder", "sandbox", "state", "added")
        with Horizontal(id="bar"):
            for key, action, label in BAR:
                yield Button(f"{label} ({key})", id=f"bar-{action}", compact=True)
        yield make_table("requests", "Waiting requests (r: review)", "agent", "tool", "folder", "expires in")
        yield make_table("events", "Recent events", "time", "actor", "action", "detail")
        output = Output(id="output")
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
        if images.warning():
            self.say(images.warning() + " Here: b, then u.", "warning")
        self.poll_lab()
        self.poll_sandboxes()
        self.set_interval(1.0, self.poll_lab)
        self.set_interval(5.0, self.poll_sandboxes)
        self.set_interval(0.3, self.poll_job)
        self.on_resize()
        if self.mode == "guided":
            self.show_guided()
        elif self.mode is None:
            self.push_screen(tui_guided.ModeQuestion(), self.chosen_mode)

    def on_resize(self):
        # Only where the tables keep their room.
        for mark in self.screen_stack[0].query("#mark"):
            mark.fit(self.size, from_height=44)

    # --- the guided mode ----------------------------------------------------

    def chosen_mode(self, mode):
        try:
            guided.remember(mode)
        except OSError as error:
            self.say(error, "warning")
        self.mode = mode
        if mode == "guided":
            self.show_guided()

    def action_guided(self):
        self.chosen_mode("guided")

    def show_guided(self):
        """The home screen if something runs or is starting, else the wizard."""
        if self.job or session.sessions():
            self.push_screen(tui_guided.Home(), self.left_home)
        else:
            self.push_screen(tui_guided.Wizard(), self.left_wizard)

    def left_wizard(self, answer):
        if answer == "expert":
            self.chosen_mode("expert")
        elif answer:
            planned = answer[1]
            self.start_job(planned["args"], planned["folder"])
            self.push_screen(tui_guided.Home(), self.left_home)

    def left_home(self, answer):
        if answer == "expert":
            self.chosen_mode("expert")
        elif answer == "new":
            self.failed = False
            self.push_screen(tui_guided.Wizard(), self.left_wizard)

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
        halted = self.halted = bool(data["state"]["halted"])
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
        state = ("stop incomplete" if manifest.get("stopping")
                 else "interrupted: stop it" if session.interrupted(manifest)
                 else self.states.get(name, "?" if name else "starting"))
        return manifest["id"], [", ".join(r["agent"] for r in resources), manifest.get("project") or "no folder",
                                name, state, len(manifest.get("grants", [])) or ""]

    def announce(self, row):
        self.bell()
        folder = self.folders.get(row["session"])
        message = (f"{row['agent'] or 'An agent'}{f' in {os.path.basename(folder)}' if folder else ''}"
                   f" asks for {row['tool']}")
        if not isinstance(self.screen, tui_guided.Home):  # it shows the question itself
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

    def start_job(self, args, cwd=None, then=None):
        """`then`: (args, cwd) of the command to run next, if this one succeeds."""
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
        self.output.write_line(clean(f"$ dr-tako {' '.join(args)}"))
        self.tail.clear()
        self.failed = False
        self.job = {"process": process, "log": Path(log), "read": 0, "name": args[0], "then": then}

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
            self.tail.append(clean(line))
        if code is None:
            return
        name, then, self.job = self.job["name"], self.job["then"], None
        self.failed = bool(code)
        log.unlink(missing_ok=True)
        if code:  # the guided screen shows no output, so say why here
            reason = next((line for line in reversed(self.tail) if line.startswith("Error:")), None)
            self.say(reason or f"`dr-tako {name}` failed: see Output.", "error")
        else:
            self.say(f"`dr-tako {name}` finished.")
        for line in self.tail:
            if line.startswith(gitguard.NOTICE):
                self.say(line, "warning")
        self.poll_lab()
        self.poll_sandboxes()
        if then and not code:
            self.start_job(*then)

    # --- actions ------------------------------------------------------------

    def check_action(self, action, parameters):
        """The keys of this screen do nothing under a dialog."""
        return action == "quit" or not isinstance(self.screen, ModalScreen)

    async def action_quit(self):
        if self.job or self.working:
            self.say("An operation is still running. Quit when it has finished.", "warning")
            return
        running = len(self.manifests)
        self.exit(message=f"{running} session(s) still running. `dr-tako stop --all` stops them." if running else None)

    def action_new(self):
        def answered(answer):
            if not answer:
                return
            args, folder = answer
            # A gateway was just chosen: `setup` would ask for a model again.
            if ((paths.HOME / "choose-model").exists() and "gateway" not in args
                    and not self.in_terminal(command("setup"))):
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

    def connect(self, server):
        """Add a ready-made tool server, in the terminal if it has something to ask. True once lab.json has it."""
        def there():
            return server in settings.load()["servers"] and (server != "github" or github_token_kept())

        def github_token_kept():
            ours = settings.load()["servers"]["github"].get("command") == configure.GITHUB_SERVER["command"]
            return (gateway.SECRETS / "github.env").exists() or not ours
        try:
            if there():
                return True
            return self.in_terminal(command("connect", server)) and there()
        except PROBLEMS as error:
            self.say(error, "error")
            return False

    def selected_session(self):
        ident = key_of(self.sessions_table)
        found = next((m for m in self.manifests if m["id"] == ident), None)
        if not found:
            self.say("No session selected.", "warning")
        return found

    def action_attach(self):
        manifest = self.selected_session()
        if manifest and manifest["resources"]:
            self.attach(manifest)

    def attach(self, manifest):
        record = manifest["resources"][0]
        args = ("attach", record["agent"], "--session", manifest["id"])
        try:
            opened = session.open_terminal(f"attach-{record['name']}", "-m", "dr_tako.cli", *args)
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
        url = f"http://127.0.0.1:{manifest['grafana']['port']}/d/dr-tako-supervision"
        desktop.open_browser(url)
        self.say(f"{url}  (no login to view; to edit: user admin, password in {paths.HOME / 'grafana-password'})")

    def action_doctor(self):
        self.start_job(["doctor"])

    # --- access and settings ------------------------------------------------

    def on_button_pressed(self, event):
        ident = event.button.id or ""
        if ident.startswith("bar-"):
            getattr(self, "action_" + ident.removeprefix("bar-"))()

    def in_background(self, action, done):
        """Run something slow in a thread, then `done(result)` here. Errors are shown."""
        self.working += 1

        def finish(result, error):
            self.working -= 1
            if error:
                self.say(error, "error")
                return None
            return done(result)  # call_from_thread awaits a coroutine

        def work_():
            try:
                result, error = action(), None
            except PROBLEMS as caught:
                result, error = None, str(caught)
            self.call_from_thread(finish, result, error)
        self.run_worker(work_, thread=True)

    def action_add_folder(self):
        tui_access.add_access(self, "folder")

    def action_add_host(self):
        tui_access.add_access(self, "host")

    def action_access(self):
        manifest = self.selected_session()
        if not manifest:
            return

        def answered(args):
            if args:
                self.start_job(args)
        self.push_screen(tui_access.Access(manifest), answered)

    def action_changes(self):
        ident = key_of(self.sessions_table)
        project = next((m.get("project") for m in self.manifests if m["id"] == ident), None)
        try:
            if not gitflow.known_clones():
                self.say("No sandbox has a clone yet: start a session with a private clone.", "warning")
                return
            self.push_screen(tui_git.Changes(os.path.realpath(project or os.getcwd())))
        except PROBLEMS as error:
            self.say(error, "error")

    def action_servers(self):
        self.push_screen(tui_access.Servers())

    def action_edit(self):
        # The highlighted session's project, else the folder the screen was opened in.
        ident = key_of(self.sessions_table)
        project = next((m.get("project") for m in self.manifests if m["id"] == ident), None)
        tui_access.edit_project(self, project or os.path.realpath(os.getcwd()))

def run():
    message = Lab(guided.start_mode()).run()
    if message:
        print(message)
