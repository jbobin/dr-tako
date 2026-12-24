"""The guided mode: a wizard that starts a task, and one plain screen to follow it."""
import json
import os
import time

from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, RadioButton, RadioSet, Static

from agentlab import guided
from agentlab import lab
from agentlab import session
from agentlab.tui_widgets import ARM_DELAY, PROBLEMS, Choice, Dialog, Logo, clean, clean_lines

class ModeQuestion(Dialog):
    BINDINGS = []  # it is answered, not closed

    def compose(self):
        with Vertical(classes="box"):
            yield Logo()
            yield Static("Welcome to Agent Lab. How would you like to use it?\n"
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

class Wizard(ModalScreen):
    BINDINGS = [Binding("v", "dismiss('expert')", "Expert view"), Binding("q", "app.quit", "Quit")]

    def __init__(self):
        super().__init__(classes="page")
        self.step, self.results, self.options, self.choice = "ready", None, None, None
        self.wanted, self.folder, self.planned = "try", os.getcwd(), None

    def compose(self):
        yield Static("Agent Lab", classes="banner")
        yield Logo()
        yield Static(TITLES[self.step], classes="title", markup=False)
        with VerticalScroll(classes="content"):
            yield from getattr(self, f"show_{self.step}")()
        with Horizontal(classes="buttons"):
            yield Button("Quit (q)", id="quit")
            yield Button("Expert view (v)", id="expert")
            if self.step != "ready":
                yield Button("Back", id="back")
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
        with RadioSet(id="task"):
            for ident, (title, _, _) in guided.TASKS.items():
                yield RadioButton(title, value=ident == self.wanted, id=f"task-{ident}")
        yield Static("\n".join(f"{title}: {meaning}" for title, meaning, _ in guided.TASKS.values()) + "\n", markup=False)
        yield Static("Folder, for “Look at my project” (the full path):", markup=False)
        yield Input(self.folder, id="folder")

    def show_preview(self):
        yield Static(clean_lines(self.planned["preview"]), id="preview", markup=False)
        note = "\n\nThe first start downloads the assistant and can take several minutes."
        if self.planned["values"]["host_services"]:
            note += ("\nIn the assistant's window you will be asked to allow it to reach the model on this "
                     "computer: answer yes.")
        yield Static(note, markup=False)

    def can_go_on(self):
        if self.step == "ready":
            return self.results is not None and all(state != "fail" for state, _ in self.results)
        return self.step != "ai" or self.options is not None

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

    def keep_answers(self):
        if self.step == "ai" and self.options:
            self.choice = self.options[max(self.query_one("#ai", RadioSet).pressed_index, 0)]
        if self.step == "task":
            self.wanted = list(guided.TASKS)[max(self.query_one("#task", RadioSet).pressed_index, 0)]
            self.folder = self.query_one("#folder", Input).value.strip()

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
        index = STEPS.index(self.step)
        if ident == "back":
            self.step = STEPS[index - 1]
        elif self.step == "preview":
            try:
                guided.prepare(self.planned)
            except PROBLEMS as error:
                self.app.say(error, "error")
                return
            self.dismiss(("start", self.planned))
            return
        else:
            if self.step == "task":
                try:
                    self.planned = guided.plan(self.wanted, self.choice, self.folder)
                except PROBLEMS as error:
                    self.app.say(error, "error")
                    return
            self.step = STEPS[index + 1]
            if self.step == "ai" and self.options is None:
                self.look_for_models()
        await self.redraw()

class Home(ModalScreen):
    """One assistant, its questions, and three things to do with it."""
    BINDINGS = [Binding("v", "dismiss('expert')", "Expert view"), Binding("y", "decide(True)", "Allow once"),
                Binding("n", "decide(False)", "Deny"), Binding("o", "open", "Open assistant"),
                Binding("q", "app.quit", "Quit")]

    def __init__(self):
        super().__init__(classes="page")
        self.manifest, self.request, self.armed, self.details = None, None, False, False

    def compose(self):
        yield Static("Agent Lab", classes="banner")
        with Horizontal(id="top"):
            yield Logo()
            yield Static(id="state", markup=False)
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
        self.query_one("#finish").display = self.manifest is not None  # "New task" takes its room
        self.query_one("#finish").disabled = self.manifest is None or bool(app.job)
        self.query_one("#new").display = self.manifest is None and not app.job
        self.query_one("#pause", Button).label = "Resume tools" if app.halted else "Pause tools"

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
        elif ident == "open":
            self.action_open()
        elif ident == "finish" and self.manifest:
            self.finish()
