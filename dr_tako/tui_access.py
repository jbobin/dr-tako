"""The screens that change what agents can reach: added folders and websites, MCP servers, project settings."""
import json
from pathlib import Path

from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Checkbox, DataTable, Input, Label, Select, Static, TextArea

from dr_tako import configure
from dr_tako import sandboxes
from dr_tako import settings
from dr_tako import summary
from dr_tako.tui_examples import Catalogue
from dr_tako.tui_widgets import PROBLEMS, Choice, Dialog, clean, clean_lines, fill, key_of, make_table

MODES = [("Ask me each time", "approval"), ("Allow without asking", "allow"), ("Block", "deny")]

# --- the model gateway -------------------------------------------------------

class Gateway(Dialog):
    """Where the organisation's model gateway is. Shows what is saved, so that Enter keeps it."""
    def __init__(self, document):
        super().__init__()
        self.current, self.expected = document["gateway"] or {}, settings.revision(document)

    def compose(self):
        with Vertical(classes="box tall"):  # the whole height: a refusal must not push the buttons out of 24 lines
            yield Label("Your organisation's AI gateway")
            yield Label("Address")
            yield Input(self.current.get("url", ""), id="url", placeholder="https://llm.example.com/v1")
            yield Label("Model name")
            yield Input(self.current.get("model", ""), id="model", placeholder="the name the gateway gives it")
            yield Label("API it speaks")
            yield Select([("openai", "openai"), ("anthropic", "anthropic")], value=self.current.get("wire", "openai"),
                         allow_blank=False, id="wire")
            yield Static("Your prompts and what the assistant reads are sent there.", id="problem", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Use it", id="use", variant="primary")

    def on_input_submitted(self, event):
        self.accept()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "cancel":
            self.dismiss(False)
        else:
            self.accept()

    def accept(self):
        gateway = {"url": self.query_one("#url", Input).value.strip(), "wire": self.query_one("#wire", Select).value,
                   "model": self.query_one("#model", Input).value.strip()}
        try:
            configure.set_gateway(gateway, self.expected)
        except PROBLEMS as error:
            problem = self.query_one("#problem", Static)
            problem.update(clean(str(error)))
            problem.add_class("fail")
            return
        self.dismiss(True)

def ask_gateway(app, then):
    """Ask where the gateway is, and for its key if sbx holds none, then call `then`. Cancel calls nothing."""
    try:
        document = settings.load()
    except PROBLEMS as error:
        app.say(error, "error")
        return

    def answered(saved):
        if not saved:
            return
        name = sandboxes.gateway_provider()
        try:
            if not sandboxes.has_secret(name):
                # sbx asks for it in the terminal: the key never passes through here.
                app.in_terminal([sandboxes.executable("sbx"), "secret", "set", name])
                if not sandboxes.has_secret(name):
                    app.say(f"No key is stored for the gateway. If it needs one: sbx secret set {name}", "warning")
        except PROBLEMS as error:
            app.say(f"Could not check the gateway's key: {error}", "warning")
        app.call_later(then)
    app.push_screen(Gateway(document), answered)

# --- folders and websites ---------------------------------------------------

class AddAccess(Dialog):
    def __init__(self, kind, project, keep=True):
        super().__init__()
        self.kind, self.project, self.keep = kind, project, keep

    def compose(self):
        with Vertical(classes="box"):
            if self.kind == "folder":
                yield Label("Folder to add (full path)")
                yield Input(id="value", placeholder="/Users/you/data")
                yield Select([("read only", "ro"), ("read and write (the agent can change your files)", "rw")],
                             value="ro", allow_blank=False, id="access")
            else:
                yield Label("Website to open (host, or host:port)")
                yield Input(id="value", placeholder="pypi.org:443")
                if not self.keep:
                    yield Static("Python packages: pypi.org and files.pythonhosted.org\nNode packages: "
                                 "registry.npmjs.org", markup=False)
            if self.keep:
                yield Checkbox("Keep for this project (later starts make a new sandbox with it)", id="keep",
                               disabled=not self.project)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Add…", id="next", variant="primary")

    def on_input_submitted(self, event):
        self.accept()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "cancel":
            self.dismiss(None)
        else:
            self.accept()

    def accept(self):
        value = self.query_one("#value", Input).value.strip()
        if not value:
            self.app.say("Nothing to add.", "warning")
            return
        if self.kind == "folder":
            path = Path(value).expanduser()
            if not path.is_absolute() or not path.is_dir() or ":" in value:
                self.app.say("Give the full path of an existing folder.", "error")
                return
            value = f"{path.resolve()}:{self.query_one('#access', Select).value}"
        else:
            if ":" not in value:
                value += ":443"
            try:
                value, = settings.egress_rules([value])
            except ValueError as error:
                self.app.say(error, "error")
                return
        self.dismiss((value, self.keep and self.query_one("#keep", Checkbox).value))

def what_opens(kind, value):
    if kind == "host":
        return (f"The agent will be able to connect to {value}. It can send there anything it can read, "
                "including your shared files.")
    path, access = value.rsplit(":", 1)
    if access == "rw":
        return (f"The agent will be able to read, change and delete everything in {path}. Review what it changes "
                "before you run any of it.")
    return f"The agent will be able to read everything in {path}."

def add_access(app, kind, manifest=None, keep=True):
    """`manifest`: the session, else the one selected on the expert screen. `keep`: offer to save it too."""
    manifest = manifest or app.selected_session()
    if not manifest or not manifest["resources"]:
        return

    def typed(answer):
        if not answer:
            return
        value, kept = answer

        def confirmed(yes):
            if yes:
                app.start_job(["grant", kind, value, "--session", manifest["id"], *(["--keep"] if kept else [])])
        later = ("\nIt is also saved for this project: the next start makes a new sandbox, without the work in this one."
                 if kept else "")
        until = "Until the session stops." if keep else "Until you press Finish."
        app.push_screen(Choice(f"{what_opens(kind, value)}\n{until}{later}", ("add", "Add it")),
                        confirmed)
    app.push_screen(AddAccess(kind, manifest.get("project"), keep), typed)

class Access(Dialog):
    """What a running sandbox can reach, by its exact rules. What was added while it runs can be removed."""
    BINDINGS = [Binding("escape", "dismiss(None)", "Close"), Binding("d", "remove", "Remove")]

    def __init__(self, manifest):
        super().__init__()
        self.manifest = manifest

    def compose(self):
        with Vertical(classes="box wide tall"):
            yield Static('"(added)" goes when the session stops.  d: remove it now   Esc: close', markup=False)
            yield make_table("added", "What it can reach", "kind", "it can", "what")

    def on_mount(self):
        self.table = self.query_one("#added", DataTable)
        record = self.manifest["resources"][0]
        try:
            found = summary.rows(record["box"], record["agent"], settings.load(), self.manifest.get("grants", []),
                                 self.manifest.get("project"), record.get("kit", ()),
                                 self.manifest.get("network"))
        except PROBLEMS as error:
            self.app.say(error, "error")
            return
        found.sort(key=lambda row: not row[0].startswith("added:"))  # what can be removed comes first
        fill(self.table, [(key, [kind, can, clean(what)]) for key, kind, can, what in found])
        self.table.focus()

    def action_remove(self):
        key = key_of(self.table)
        if key is None or not key.startswith("added:"):
            self.app.say("Only folders and websites added while it runs can be removed here.")
            return
        entry = self.manifest["grants"][int(key.removeprefix("added:"))]
        self.dismiss(["revoke", entry["kind"], entry["value"], "--session", self.manifest["id"]])

# --- project settings -------------------------------------------------------

class Editor(Dialog):
    BINDINGS = [Binding("escape", "close", "Close"), Binding("ctrl+s", "save", "Save"),
                Binding("ctrl+o", "examples", "Examples")]

    def __init__(self, folder, original):
        super().__init__()
        self.folder, self.original = folder, original
        self.opened = json.dumps(original, indent=2)

    def compose(self):
        with Vertical(classes="box wide tall"):
            with Vertical(id="editing"):
                yield Static(clean_lines(f"Settings of {self.folder}, over lab.json.\n"
                                         '"defaults": every agent. "sandboxes": one agent. See the examples.'),
                             markup=False)
                yield TextArea(self.opened, id="text")
                yield Static("", id="problem", markup=False)
                with Horizontal(classes="buttons"):
                    yield Button("Examples (^o)", id="examples")
                    yield Button("Cancel", id="cancel")
                    yield Button("Save… (^s)", id="save", variant="primary")
            with Vertical(id="reading"):
                yield Static("Examples. Arrows: choose. Tab: read the details.", markup=False)
                yield Catalogue()
                with Horizontal(classes="buttons"):
                    yield Button("Back (^o)", id="back")
                    yield Button("Add to my settings", id="use", variant="primary")

    def on_mount(self):
        self.query_one("#reading").display = False
        self.query_one("#text").focus()

    def show_examples(self, shown):
        self.query_one("#editing").display = not shown
        self.query_one("#reading").display = shown
        self.query_one("#examples-list" if shown else "#text").focus()

    def action_examples(self):
        self.show_examples(not self.query_one("#reading").display)

    def action_close(self):
        if self.query_one("#reading").display:
            self.show_examples(False)
        else:
            self.dismiss(None)

    def use_example(self):
        chosen = self.query_one(Catalogue).chosen
        text = self.query_one("#text", TextArea)
        try:
            text.text = configure.add_example(chosen["name"], text.text, self.folder, settings.load())
        except PROBLEMS + (TypeError, AttributeError, KeyError) as error:
            self.app.say(f"Fix the settings you typed first: {error}", "error")
            return
        self.query_one("#problem", Static).update(clean(f"Added {chosen['title']}. To change: {chosen['change']}"))
        self.show_examples(False)

    def on_button_pressed(self, event):
        event.stop()
        actions = {"cancel": lambda: self.dismiss(None), "save": self.action_save, "examples": self.action_examples,
                   "back": self.action_examples, "use": self.use_example}
        actions[event.button.id]()

    def action_save(self):
        problem = self.query_one("#problem", Static)
        try:
            document = configure.check_project(self.folder, self.query_one("#text", TextArea).text)
        except PROBLEMS as error:
            problem.update(clean_lines(f"Not saved: {error}"))
            return
        problem.update("")
        changes = settings.diff(self.original, document)
        if not changes:
            self.app.say("Nothing changed.")
            return
        lines = [f"{'ACCESS  ' if c['sensitive'] else ''}{c['path']}: {json.dumps(c['old'])} -> {json.dumps(c['new'])}"
                 for c in changes]

        def confirmed(yes):
            if not yes:
                return
            try:
                path = configure.save_project_edit(self.folder, self.original, document)
            except PROBLEMS as error:
                problem.update(clean_lines(f"Not saved: {error}"))
                return
            self.app.say(f"Saved {path}. Sandbox changes apply to a new sandbox at the next start here.")
            self.dismiss(None)
        self.app.push_screen(Choice("\n".join(["Save these changes?", *lines]), ("save", "Save")), confirmed)

def edit_project(app, folder):
    try:
        original = settings.load_project(folder)
    except PROBLEMS as error:
        app.say(f"Cannot read {settings.project_file(folder)}: {error}", "error")
        return
    app.push_screen(Editor(folder, original))

# --- MCP servers -------------------------------------------------------------

class AddServer(Dialog):
    def compose(self):
        with Vertical(classes="box"):
            yield Label("Name (lowercase letters, digits, hyphens)")
            yield Input(id="name")
            yield Label("URL, or the command that runs it")
            yield Input(id="address", placeholder="https://example.com/mcp   or   npx -y some-mcp-server")
            yield Label("Secret, optional (KEY=value; MCP_TOKEN=… for a URL)")
            yield Input(id="secret", password=True)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Next…", id="next", variant="primary")

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        name, address, secret = (self.query_one(f"#{ident}", Input).value for ident in ("name", "address", "secret"))
        try:
            server = configure.parse_server(name.strip(), address)
            if name.strip() in settings.load()["servers"]:
                raise ValueError(f"A server named {name.strip()} exists. Change it with `t`, or remove it first.")
        except PROBLEMS as error:
            self.app.say(error, "error")
            return
        self.dismiss((name.strip(), server, secret))

class Tools(Dialog):
    """What each tool of a server may do."""
    def __init__(self, name, modes):
        super().__init__()
        self.server, self.modes = name, modes

    def compose(self):
        with Vertical(classes="box wide"):
            yield Static(f"Tools of {self.server}. This applies to every agent; waiting requests are cancelled.",
                         markup=False)
            with VerticalScroll(classes="tools"):
                for number, (tool, mode) in enumerate(self.modes.items()):
                    yield Label(tool, markup=False)
                    yield Select(MODES, value=mode, allow_blank=False, compact=True, id=f"tool-{number}")
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="save", variant="primary")

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        self.dismiss({tool: self.query_one(f"#tool-{number}", Select).value
                      for number, tool in enumerate(self.modes)})

class Servers(Dialog):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close"), Binding("a", "add", "Add"),
                Binding("t", "tools", "Tools"), Binding("d", "remove", "Remove")]

    def compose(self):
        with Vertical(classes="box wide"):
            yield Static("MCP servers, for every agent. They run on your computer, outside the sandboxes.\n"
                         "a: add   t: tool permissions   d: remove   Esc: close", markup=False)
            yield make_table("servers", "Servers", "name", "address", "ask", "allow", "block")

    def on_mount(self):
        self.table = self.query_one("#servers", DataTable)
        self.table.focus()
        self.load()

    def load(self):
        try:
            document = settings.load()
        except PROBLEMS as error:
            self.app.say(error, "error")
            return
        rows = []
        for name, server in document["servers"].items():
            modes = [mode for tool, mode in document["policy"]["tools"].items() if tool.startswith(name + "__")]
            rows.append((name, [name, server.get("url") or " ".join(server["command"]),
                                *(modes.count(mode) for mode in ("approval", "allow", "deny"))]))
        fill(self.table, rows)

    def change(self, name, server, modes, expected, done=None):
        def finished(notes):
            for note in notes:
                self.app.say(note, "warning")
            self.app.say(f"{name}: saved. An agent that does not see the change needs to be attached again.")
            if self.is_attached:
                self.load()
        self.app.in_background(lambda: configure.change_server(name, server, modes, expected), finished)

    def choose_tools(self, name, server, fresh, discard=lambda: None):
        """List the server's tools, ask what each may do, and save. `discard` undoes a half-made addition."""
        def listed(result):
            expected, names, current = result
            if not names:
                discard()
                self.app.say(f"{name} offers no tool the lab can use. Nothing saved.", "warning")
                return
            modes = {tool: current.get(f"{name}__{tool}", "approval" if fresh else "deny") for tool in names}

            def chosen(picked):
                if picked is None:
                    discard()
                    return
                allowed = [tool for tool, mode in picked.items() if mode == "allow"]

                def confirmed(yes):
                    if yes:
                        self.change(name, server, picked, expected)
                    else:
                        discard()
                if allowed:
                    self.app.push_screen(Choice("These run on your computer without asking you:\n"
                                                + ", ".join(allowed), ("allow", "Save")), confirmed)
                else:
                    confirmed(True)
            self.app.push_screen(Tools(name, modes), chosen)

        def ask():
            document = settings.load()
            try:
                names = configure.server_tool_names(name, server)
            except ValueError:
                discard()
                raise
            return settings.revision(document), names, document["policy"]["tools"]
        self.app.say(f"Asking {name} for its tools…")
        self.app.in_background(ask, listed)

    def action_add(self):
        def typed(answer):
            if not answer:
                return
            name, server, secret = answer

            def confirmed(yes):
                if not yes:
                    return
                try:
                    written = configure.write_secret(name, secret)
                except PROBLEMS as error:
                    self.app.say(error, "error")
                    return
                self.choose_tools(name, server, True, lambda: written and written.unlink(missing_ok=True))
            if "url" in server:
                question = f"Connect to {server['url']} from your computer, to list its tools?"
            else:
                question = ("This program will run ON YOUR COMPUTER, with your permissions, outside any sandbox:\n"
                            f"{' '.join(server['command'])}\nOnly add servers you trust.")
            self.app.push_screen(Choice(question, ("run", "Continue")), confirmed)
        self.app.push_screen(AddServer(), typed)

    def action_tools(self):
        name = key_of(self.table)
        if name:
            self.choose_tools(name, settings.load()["servers"][name], False)

    def action_remove(self):
        name = key_of(self.table)
        if not name:
            return
        expected = settings.revision(settings.load())

        def confirmed(yes):
            if yes:
                self.change(name, None, None, expected)
        self.app.push_screen(Choice(f"Remove the server {name} and its permissions, for every agent?\n"
                                    "Its secrets file, if any, is kept.", ("remove", "Remove")), confirmed)
