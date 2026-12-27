"""The guided mode: a wizard that starts a task, and one plain screen to follow it."""
import json
import os
import time

from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, DataTable, Footer, Input, Label, RadioButton, RadioSet, Select, Static

from dr_tako import configure
from dr_tako import gitflow
from dr_tako import guided
from dr_tako import lab
from dr_tako import session
from dr_tako import settings
from dr_tako import tui_access
from dr_tako import tui_git
from dr_tako.tui_widgets import (ARM_DELAY, PROBLEMS, Choice, Dialog, Logo, clean, clean_lines, fill, key_of,
                                  make_table)

class ModeQuestion(Dialog):
    BINDINGS = []  # it is answered, not closed

    def compose(self):
        with Vertical(classes="box"):
            yield Logo()
            yield Static("Welcome to Dr.Tako. How would you like to use it?\n"
                         "You can change your mind at any time with the key v.", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Expert: every setting", id="expert")
                yield Button("Guided: step by step", id="guided", variant="primary")

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(event.button.id)

STEPS = ("ready", "ai", "task", "preview")
TITLES = {"ready": "1 of 4 — Is everything ready?", "ai": "2 of 4 — Which AI should answer?",
          "task": "3 of 4 — What do you want to do?", "preview": "4 of 4 — What it will be able to do"}

PACKAGES = {"python": "Python and its packages (Debian, PyPI)", "rust": "Rust and its crates (Debian, crates.io)"}

class Wizard(ModalScreen):
    BINDINGS = [Binding("v", "dismiss('expert')", "Expert view"), Binding("q", "app.quit", "Quit")]

    def __init__(self):
        super().__init__(classes="page")
        self.step, self.results, self.options, self.choice = "ready", None, None, None
        self.wanted, self.folder, self.planned = "try", os.getcwd(), None
        self.github, self.address, self.downloading = [], "", False
        self.extras = {"change": False, "work": "", "packages": []}  # of the task "work"

    def compose(self):
        yield Static("Dr.Tako", classes="banner")
        yield Logo()
        yield Static(TITLES[self.step], classes="title", markup=False)
        with VerticalScroll(classes="content"):
            yield from getattr(self, f"show_{self.step}")()
        with Horizontal(classes="buttons"):
            yield Button("Quit (q)", id="quit")
            yield Button("Expert view (v)", id="expert")
            if self.step != "ready":
                yield Button("Back", id="back", disabled=self.downloading)
            else:
                yield Button("Check again", id="again")
            yield Button("Start" if self.step == "preview" else "Next", id="next", variant="primary",
                         disabled=not self.can_go_on())
        yield Footer()

    def show_ready(self):
        if self.results is None:
            yield Static("Checking… this can take a minute.", markup=False)
            return
        for state, text in self.results:
            mark = {"ok": "✓", "warn": "!", "fail": "✗ To do:"}[state]
            yield Static(clean(f"{mark} {text}"), classes=state, markup=False)

    def show_ai(self):
        if self.options is None:
            yield Static("Looking for models on this computer…", markup=False)
            return
        with RadioSet(id="ai"):
            for number, option in enumerate(self.options):
                yield RadioButton(clean(option[0]), value=option == self.choice, id=f"ai-{number}")
        yield Static("With an account, you sign in once inside the assistant's window.", markup=False)

    def show_task(self):
        if self.downloading:
            yield Static(clean(f"Downloading {self.address} into {self.folder}… this can take several minutes."),
                         markup=False)
            return
        with RadioSet(id="task"):
            for ident, (title, _, _) in guided.TASKS.items():
                yield RadioButton(title, value=ident == self.wanted, id=f"task-{ident}")
        yield Static(guided.TASKS[self.wanted][1] + "\n", id="meaning", markup=False)
        with Vertical(id="download") as download:
            yield Static("GitHub repository to download first, when you press Next (optional). The folder below must "
                         "then be new or empty:", markup=False)
            yield Input(self.address, placeholder="https://github.com/owner/project", id="address")
        download.styles.height = "auto"
        download.display = self.wanted == "copy"
        yield Static("Folder, for your project or your data (the full path):", markup=False)
        yield Input(self.folder, id="folder")
        with Vertical(id="work-options") as options:
            yield Checkbox("Let it change this folder (otherwise it only reads it)", self.extras["change"],
                           id="change", compact=True)
            yield Static("Work folder it can write in, for tests for instance (optional; the full path):", markup=False)
            yield Input(self.extras["work"], id="work")
            yield Static("It may download, to run the tests:", markup=False)
            for language, label in PACKAGES.items():
                yield Checkbox(label, language in self.extras["packages"], id=f"packages-{language}", compact=True)
        options.styles.height = "auto"
        options.display = self.wanted == "work"
        yield Static("GitHub, for work on your project or a copy, Python or Rust:", markup=False)
        yield Checkbox("Read public repositories (opens github.com)", "public" in self.github, id="public",
                       compact=True)
        yield Checkbox("My repositories, asking me each time (needs a token and Docker)", "mine" in self.github,
                       id="mine", compact=True)

    def on_radio_set_changed(self, event):
        if event.radio_set.id == "task":
            self.query_one("#meaning", Static).update(list(guided.TASKS.values())[event.index][1] + "\n")
            self.query_one("#download").display = list(guided.TASKS)[event.index] == "copy"
            self.query_one("#work-options").display = list(guided.TASKS)[event.index] == "work"

    def show_preview(self):
        yield Static(clean_lines(self.planned["preview"]), id="preview", markup=False)
        note = "\n\nThe first start downloads the assistant and can take several minutes."
        if self.planned["values"]["host_services"]:
            note += ("\nIn the assistant's window you will be asked to allow it to reach the model service on "
                     "this computer: answer yes.")
        yield Static(note, markup=False)

    def can_go_on(self):
        if self.step == "ready":
            return self.results is not None and all(state != "fail" for state, _ in self.results)
        return not self.downloading and (self.step != "ai" or self.options is not None)

    def on_mount(self):
        self.check()

    def on_resize(self):
        self.query_one(Logo).fit(self.app.size)

    async def redraw(self):
        await self.recompose()
        self.on_resize()  # a new octopus, to be fitted again

    def check(self):
        self.results = None

        async def found(results):
            self.results = results
            if self.is_attached:
                await self.redraw()
        self.app.in_background(guided.checks, found)

    def look_for_models(self):
        async def found(options):
            self.options = options
            self.choice = self.choice if self.choice in options else options[0]
            if self.is_attached:
                await self.redraw()
        self.app.in_background(guided.choices, found)

    async def download(self):
        """The repository first, in a thread, then the preview of it."""
        address, folder = self.address, self.folder

        def fetch():
            try:
                return gitflow.download(address, folder), None
            except PROBLEMS as error:  # returned, so that the buttons come back
                return None, error

        async def done(result):
            found, error = result
            self.downloading = False
            if not self.is_attached:
                if found:
                    self.app.say(f"{address} is in {found[0]}.")
                return
            if error:
                self.app.say(error, "error")
            else:
                self.folder, new = found
                self.app.say(f"Downloaded into {self.folder}." if new else
                             f"{self.folder} already holds this repository: used as it is, not updated.")
                if self.make_plan():
                    self.step = "preview"
            await self.redraw()
        self.downloading = True
        await self.redraw()
        self.app.in_background(fetch, done)

    def make_plan(self):
        """What would start, for the preview. False if it cannot, which is said."""
        try:
            github = self.github if self.wanted in guided.GITHUB else []
            self.planned = guided.plan(self.wanted, self.choice, self.folder, github,
                                       self.extras if self.wanted == "work" else None)
        except PROBLEMS as error:
            self.app.say(error, "error")
            return False
        return True

    def keep_answers(self):
        if self.step == "ai" and self.options:
            self.choice = self.options[max(self.query_one("#ai", RadioSet).pressed_index, 0)]
        if self.step == "task":
            self.wanted = list(guided.TASKS)[max(self.query_one("#task", RadioSet).pressed_index, 0)]
            self.folder = self.query_one("#folder", Input).value.strip()
            self.address = self.query_one("#address", Input).value.strip()
            self.extras = {"change": self.query_one("#change", Checkbox).value,
                            "work": self.query_one("#work", Input).value.strip(),
                            "packages": [p for p in PACKAGES if self.query_one(f"#packages-{p}", Checkbox).value]}
            self.github = [ident for ident in ("public", "mine") if self.query_one(f"#{ident}", Checkbox).value]

    async def on_button_pressed(self, event):
        event.stop()
        ident = event.button.id
        if ident == "quit":
            await self.app.action_quit()
            return
        if ident == "expert":
            self.dismiss("expert")
            return
        if ident == "again":
            self.check()
            await self.redraw()
            return
        self.keep_answers()
        if ident == "next" and self.step == "ai" and self.choice[2] == "gateway":
            async def configured():
                self.step = "task"
                await self.redraw()
            tui_access.ask_gateway(self.app, configured)
            return
        index = STEPS.index(self.step)
        if ident == "back":
            self.step = STEPS[index - 1]
        elif self.step == "preview":
            if "github" in self.planned["values"]["servers"] and not self.app.connect("github"):
                return
            try:
                args = guided.prepare(self.planned)
            except guided.Changed as error:
                self.planned = error.planned
                self.app.say(error, "warning")
                await self.redraw()
                return
            except PROBLEMS as error:
                self.app.say(error, "error")
                return
            self.dismiss(("start", {**self.planned, "args": args}))
            return
        else:
            if self.step == "task":
                if self.wanted == "copy" and self.address:
                    await self.download()
                    return
                if not self.make_plan():
                    return
            self.step = STEPS[index + 1]
            if self.step == "ai" and self.options is None:
                self.look_for_models()
        await self.redraw()

class ToolMode(Dialog):
    def __init__(self, agent, label, mode):
        super().__init__()
        self.agent, self.label, self.mode = agent, label, mode

    def compose(self):
        with Vertical(classes="box"):
            yield Label(clean(f"{self.label}, for {self.agent} only. Waiting questions are cancelled."), markup=False)
            yield Select(tui_access.MODES, value=self.mode, allow_blank=False, id="mode")
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="save", variant="primary")

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(self.query_one("#mode", Select).value if event.button.id == "save" else None)

class Reach(Vertical):
    """What the running assistant can reach, and the ways to change it: part of the home screen."""

    def __init__(self):
        super().__init__(id="reach-panel")
        self.rows = []
        self.display = False  # until there is a running assistant

    @property
    def manifest(self):
        return self.screen.manifest

    def compose(self):
        yield make_table("rows", "What it can reach", "kind", "it can", "what")
        yield Static("", id="note", markup=False)
        with Horizontal(classes="buttons"):
            for ident, label in (("folder", "+ Folder"), ("website", "+ Website"), ("change", "Change"),
                                 ("remove", "Remove"), ("servers", "Tool servers")):
                yield Button(label, id=ident, compact=True)

    def load(self):
        manifest = self.manifest
        if manifest is None:
            return
        table = self.query_one("#rows", DataTable)
        try:
            rows = guided.reach(manifest, settings.load())
        except PROBLEMS as error:
            self.query_one("#note", Static).update(clean(str(error)))
            return
        if rows != self.rows:
            self.rows = rows
            home = os.path.expanduser("~") + os.sep  # shortened, so that more of a path is in sight
            fill(table, [(key, [kind, can, "~/" + what[len(home):] if what.startswith(home) else what])
                         for key, kind, can, what in rows])
        self.query_one("#note", Static).update(
            "Working on it…" if self.app.job else "Added folders and websites are removed when you press Finish.")
        for button in self.query("#folder, #website, #change, #remove"):
            button.disabled = bool(self.app.job)

    def chosen(self):
        key = key_of(self.query_one("#rows", DataTable))
        return next((row for row in self.rows if row[0] == key), None)

    def change(self):
        row, manifest = self.chosen(), self.manifest
        if not (row and manifest):
            return
        key, _, can, what = row
        if key == "project":
            self.switch(manifest)
        elif key.startswith("tool:"):
            self.change_tool(manifest, key.removeprefix("tool:"), what)
        elif key.startswith("added:"):
            self.app.say("To change it, remove it and add it again.")
        else:
            self.app.say("This comes from your settings: change it in the expert view (v).")

    def switch(self, manifest):
        try:
            share, stop, run = guided.switch(manifest, settings.load())
        except PROBLEMS as error:
            self.app.say(error, "error")
            return
        project = manifest["project"]
        now = "read and CHANGE" if share == "rw" else "only read"

        def answered(yes):
            if yes:
                self.app.start_job(stop, project, then=(run, project))
        self.app.push_screen(Choice(f"Let your assistant {now} {project}?\nIt is stopped and started again in "
                                    "another workspace: this conversation is not carried over. The current workspace "
                                    "is kept, and comes back if you switch back.", ("switch", "Restart it")), answered)

    def change_tool(self, manifest, tool, label):
        agent = manifest["resources"][0]["agent"]
        try:
            document = settings.load()
        except PROBLEMS as error:
            self.app.say(error, "error")
            return
        expected, current = settings.revision(document), lab.effective_mode(document["policy"], tool, agent)
        name = guided.ASSISTANTS.get(agent, agent)

        def save(mode):
            def saved(notes):
                for note in notes:
                    self.app.say(note, "warning")
                self.app.say(f"{label}: saved. If the assistant does not see the change, open it again.")
                if self.is_attached:
                    self.load()
            self.app.in_background(lambda: configure.set_agent_mode(agent, tool, mode, expected), saved)

        def picked(mode):
            if mode is None or mode == current:
                return
            if mode != "allow":
                save(mode)
                return
            self.app.push_screen(Choice(f"{label} will run on your computer without asking you.", ("allow", "Allow it")),
                                 lambda yes: yes and save(mode))
        self.app.push_screen(ToolMode(name, label, current), picked)

    def take_away(self):
        row, manifest = self.chosen(), self.manifest
        if not (row and manifest):
            return
        if not row[0].startswith("added:"):
            self.app.say("Only folders and websites added while it runs can be removed here.")
            return
        entry = manifest["grants"][int(row[0].removeprefix("added:"))]
        self.app.start_job(["revoke", entry["kind"], entry["value"], "--session", manifest["id"]])

    def on_button_pressed(self, event):
        event.stop()
        ident = event.button.id
        if ident == "change":
            self.change()
        elif ident == "remove":
            self.take_away()
        elif ident == "servers":
            self.app.push_screen(tui_access.Servers())
        elif self.manifest:
            tui_access.add_access(self.app, "folder" if ident == "folder" else "host", self.manifest, keep=False)

class Home(ModalScreen):
    """One assistant, its questions, and three things to do with it."""
    BINDINGS = [Binding("v", "dismiss('expert')", "Expert view"), Binding("y", "decide(True)", "Allow once"),
                Binding("n", "decide(False)", "Deny"), Binding("o", "open", "Open assistant"),
                Binding("q", "app.quit", "Quit")]

    def __init__(self):
        super().__init__(classes="page")
        self.manifest, self.request, self.armed, self.details = None, None, False, False

    def compose(self):
        yield Static("Dr.Tako", classes="banner")
        with Horizontal(id="top"):
            yield Logo()
            yield Static(id="state", markup=False)
        yield Button("Review the changes in its copy", id="review", compact=True)
        yield Reach()
        with VerticalScroll(classes="content"):
            yield Static(id="request", markup=False)
            yield Static(id="technical", markup=False)
        with Horizontal(classes="buttons", id="answers"):
            yield Button("Technical details", id="more")
            yield Button("Deny (n)", id="deny", disabled=True)
            yield Button("Allow once (y)", id="allow", variant="warning", disabled=True)
        with Horizontal(classes="buttons"):
            yield Button("Quit (q)", id="quit")
            yield Button("Expert view (v)", id="expert")
            yield Button("New task", id="new")
            yield Button("Pause tools", id="pause")
            yield Button("Finish", id="finish")
            yield Button("Open assistant (o)", id="open", variant="primary")
        yield Footer()

    def on_mount(self):
        self.refresh_state()
        self.set_interval(0.5, self.refresh_state)

    def on_resize(self):
        self.query_one(Logo).fit(self.app.size)

    def state_text(self):
        app, manifest = self.app, self.manifest
        if manifest is None:
            if app.job:
                return "Starting your assistant… the first time can take several minutes.\n" + self.progress()
            if app.failed:
                return "It did not start:\n" + self.progress()
            return "No assistant is running. Press “New task” to start one."
        record = manifest["resources"][0]
        folder = manifest.get("project")
        name = guided.ASSISTANTS.get(record["agent"], record["agent"])
        if manifest.get("stopping") or session.interrupted(manifest):
            now = "Something was left unfinished. Press “Finish”."
        elif app.job or manifest.get("state") == "creating":
            now = "Working on it…\n" + self.progress()
        else:
            now = "It is running. Press “Open assistant” to talk to it."
        others = len(app.manifests) - 1
        more = f"\n{others} more running: see the expert view." if others else ""
        halted = "\nTools are PAUSED." if app.halted else ""
        return f"{name}" + (f" — folder {folder}" if record["box"]["folders"] else "") + f"\n{now}{halted}{more}"

    def progress(self):
        return "\n".join(list(self.app.tail)[-6:])

    def refresh_state(self):
        app = self.app
        newest = max(app.manifests, key=lambda m: m["started"], default=None)
        self.manifest = newest if newest and newest["resources"] else None
        self.query_one("#state", Static).update(clean_lines(self.state_text()))
        waiting = sorted(app.pending.values(), key=lambda row: row["created"])
        request = waiting[0] if waiting else None
        if (request and request["id"]) != (self.request and self.request["id"]):
            self.armed, self.details = False, False
            if request:  # keys typed before it appeared must not decide it
                self.set_timer(ARM_DELAY, lambda shown=request["id"]: self.arm(shown))
        self.request = request
        if request:
            left = max(0, int(request["expires_at"] - time.time()))
            text = guided.describe_request(request) + f"\n\nIf you do nothing, it is not sent ({left}s left)."
        else:
            text = "No question is waiting for you."
        self.query_one("#request", Static).update(clean_lines(text))
        technical = self.query_one("#technical", Static)
        technical.display = bool(request) and self.details
        if technical.display:
            technical.update(clean_lines(f"{request['tool']}  (id {request['id']})\n"
                                         + json.dumps(request["args"], indent=2)))
        self.query_one("#answers").display = bool(request)
        for button in self.query("#allow, #deny"):
            button.disabled = not self.armed
        self.query_one("#open").disabled = self.manifest is None
        self.show_reach(request is None and self.can_reach())
        self.query_one("#finish").display = self.manifest is not None  # "New task" takes its room
        self.query_one("#finish").disabled = self.manifest is None or bool(app.job)
        self.query_one("#new").display = self.manifest is None and not app.job
        self.query_one("#pause", Button).label = "Resume tools" if app.halted else "Pause tools"
        self.query_one("#review").display = bool(self.clone())

    def clone(self):
        """(sandbox, folder) of the copy to review: the running assistant's, else the last one made."""
        try:
            found = gitflow.known_clones()
        except PROBLEMS:
            return None
        if self.manifest:
            running = session.sandbox_names([self.manifest])
            found = [c for c in found if c[0] in running]
        return (found[-1][0], found[-1][2]) if found else None

    def can_reach(self):
        manifest = self.manifest
        return bool(manifest and manifest.get("state") != "creating" and not manifest.get("stopping")
                    and not session.interrupted(manifest))

    def show_reach(self, shown):
        """The list has the room of the question, and gives it up as soon as one is waiting."""
        panel = self.query_one(Reach)
        if shown:
            panel.load()
        if shown != panel.display:
            panel.display = shown
            self.query_one(".content").display = not shown
            # A key typed for the list must not press what takes its place.
            self.set_focus(panel.query_one("#rows") if shown else None)

    def on_screen_resume(self):
        self.request, self.armed = None, False  # a question that arrived under a dialog is armed again

    def arm(self, shown):
        if self.request and self.request["id"] == shown:
            self.armed = True
            self.refresh_state()

    def action_decide(self, approve):
        if not (self.armed and self.request):
            return
        try:
            self.app.say(f"{'Allowed' if approve else 'Denied'}: {lab.decide(self.request['id'], approve)}")
        except PROBLEMS as error:
            self.app.say(error, "error")
        self.armed = False
        self.app.poll_lab()
        self.refresh_state()

    def action_open(self):
        if self.manifest:
            self.app.attach(self.manifest)

    def finish(self):
        ident = self.manifest["id"]

        def answered(answer):
            if answer:
                self.app.start_job(["stop", "--session", ident])
        self.app.push_screen(Choice("Finish with this assistant?\nIts isolated workspace is kept for next time.",
                                    ("finish", "Finish")), answered)

    async def on_button_pressed(self, event):
        event.stop()
        ident = event.button.id
        if ident == "quit":
            await self.app.action_quit()
        elif ident in ("expert", "new"):
            self.dismiss(ident)
        elif ident in ("allow", "deny"):
            self.action_decide(ident == "allow")
        elif ident == "more":
            self.details = not self.details
            self.refresh_state()
        elif ident == "pause":
            self.app.action_halt()
        elif ident == "review" and self.clone():
            self.app.push_screen(tui_git.Keep(*self.clone()))
        elif ident == "open":
            self.action_open()
        elif ident == "finish" and self.manifest:
            self.finish()
