"""The full-screen view of a clone: what the agent did, and what you do with it. `gitflow` does the work."""
from pathlib import Path

from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Select, Static

from dr_tako import gitflow
from dr_tako.tui_widgets import Choice, Dialog, clean

SHOWN = 200_000  # characters of a diff; more would stall the screen

def cut(diff):
    return diff[:SHOWN] + ("\n… cut here: see `dr-tako git diff`." if len(diff) > SHOWN else "")

class Keep(Dialog):
    """For newcomers: what the assistant changed in its copy, then keep it or throw it away."""
    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]
    AUTO_FOCUS = "#close"
    WORDS = {"A": "new", "M": "changed", "D": "deleted", "T": "changed"}

    def __init__(self, name, folder):
        super().__init__()
        self.name_, self.folder, self.shown, self.details, self.busy = name, folder, None, False, False

    def compose(self):
        with Vertical(classes="box wide tall"):
            with VerticalScroll(classes="tools"):
                yield Static("Looking…", id="changes", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Show details", id="details")
                yield Button("Throw away", id="throw", disabled=True)
                yield Button("Keep", id="keep", variant="warning", disabled=True)
                yield Button("Close", id="close")

    def on_mount(self):
        self.look()

    def work(self, action, done, said=None):
        """`action(folder, name)`, then `done(result)` if the dialog is still open. A failure, and the text
        `said(result)`, are shown even if it was closed meanwhile."""
        self.busy = True
        for button in self.query("#keep, #throw"):
            button.disabled = True

        def run():
            try:
                with gitflow.opened(self.name_):
                    return action(self.folder, self.name_), None
            except Exception as error:
                return None, str(error)

        def finish(answer):
            self.busy = False
            result, error = answer
            if error:
                self.app.say(error, "error")
            elif said:
                self.app.say(said(result))
            if self.is_attached:
                self.enable() if error else done(result)
        self.app.in_background(run, finish)

    def enable(self):
        for button in self.query("#keep, #throw"):
            button.disabled = not (self.shown and self.shown["files"])

    def look(self):
        def done(shown):
            self.shown = shown
            self.write()
            self.enable()
        self.work(lambda folder, name: gitflow.review(folder, name, "all"), done)

    def write(self):
        shown = self.shown
        if not shown["files"]:
            text = f"The assistant has changed nothing that is not already in {self.folder}."
        else:
            lines = [f"In its copy of {self.folder}, the assistant changed:", ""]
            lines += [f"  {self.WORDS.get(letter, letter)}: {path}" + (f"   <- {why}" if why else "")
                      for letter, path, why in shown["files"]]
            if any(why for _, _, why in shown["files"]):
                lines += ["", "The marked files can run programs on your computer later: read them before you keep."]
            lines += ["", "Your own files are as before until you press Keep."]
            text = "\n".join(lines)
            if self.details:
                text += "\n\n" + cut(shown["diff"])
        self.query_one("#changes", Static).update(text)
        self.query_one("#details", Button).label = "Hide details" if self.details else "Show details"

    def on_button_pressed(self, event):
        event.stop()
        ident = event.button.id
        if ident == "close":
            self.dismiss(None)
        elif ident == "details" and self.shown:
            self.details = not self.details
            self.write()
        elif ident == "keep" and not self.busy:
            self.app.push_screen(Choice(f"Put these changes into {self.folder}?", ("keep", "Keep them")),
                                 lambda yes: yes and self.work(
                                     lambda folder, name: gitflow.keep(folder, name, self.shown),
                                     lambda _: self.look(), lambda _: "The changes are now in your project."))
        elif ident == "throw" and not self.busy:
            self.app.push_screen(Choice("Throw these changes away? Your project is not touched.\nA copy is kept in "
                                        "its Git history, under refs/dr-tako/.", ("throw", "Throw away")),
                                 lambda yes: yes and self.work(gitflow.throw_away, lambda _: self.look(),
                                                          lambda _: "Thrown away."))

class Changes(Dialog):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

    def __init__(self, folder):
        """`folder`: whose clone to show first."""
        super().__init__()
        self.clones = gitflow.known_clones()
        self.current = next((c for c in self.clones if c[2] == folder), self.clones[0])
        self.uncommitted, self.busy = False, False

    def compose(self):
        with Vertical(classes="box wide tall"):
            yield Select([(clean(f"{Path(folder).name} — {agent} ({name})"), name) for name, agent, folder in self.clones],
                         value=self.current[0], allow_blank=False, id="clone")
            with VerticalScroll(classes="tools"):
                yield Static("Looking…", id="changes", markup=False)
            yield Input(placeholder="Commit message", id="message")
            with Horizontal(classes="buttons"):
                yield Button("Uncommitted", id="view")
                yield Button("Commit", id="commit")
                yield Button("Discard", id="discard")
                yield Button("Sync", id="sync")
                yield Button("Apply", id="apply", variant="warning")
                yield Button("Push", id="push", variant="warning")
                yield Button("Close", id="close")

    def on_mount(self):
        self.show()

    def on_select_changed(self, event):
        chosen = next(c for c in self.clones if c[0] == event.value)
        if chosen != self.current:
            self.current = chosen
            self.show()

    def work(self, action, done, said=None):
        """One operation at a time, with the sandbox running: `action(folder, name)`, then `done(result)` if the dialog
        is still open. A failure, and the text `said(result)`, are shown even if it was closed meanwhile."""
        if self.busy:
            self.app.say("Still working on the last one.", "warning")
            return
        name, _, folder = self.current
        self.busy = True

        def run():
            try:
                with gitflow.opened(name):
                    return action(folder, name), None
            except Exception as error:  # shown below: a failure must not leave the dialog busy
                return None, str(error)

        def finish(answer):
            self.busy = False
            result, error = answer
            if error:
                self.app.say(error, "error")
                return
            if said:
                self.app.say(said(result))
            if self.is_attached:
                done(result)
        self.app.in_background(run, finish)

    def show(self):
        part = "uncommitted" if self.uncommitted else "commits"

        def look(folder, name):
            text = gitflow.status_text(gitflow.status(folder, name))
            shown = gitflow.review(folder, name, part)
            heading = "Uncommitted work" if self.uncommitted else "Commits not in your branch"
            return f"{text}\n\n== {heading} ==\n{gitflow.review_text(shown)}\n\n{cut(shown['diff'])}"

        def shown(text):
            self.query_one("#changes", Static).update(text)
        self.query_one("#view", Button).label = "Commits" if self.uncommitted else "Uncommitted"
        self.work(look, shown)

    def change(self, action, said):
        """An operation that changes something: say what came of it, and show the clone again."""
        self.work(action, lambda _: self.show(), said)

    def ask(self, question, answers, chosen):
        self.app.push_screen(Choice(question, *answers), lambda answer: answer and chosen(answer))

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "close":
            self.dismiss(None)
        else:
            getattr(self, "do_" + event.button.id)()

    def do_view(self):
        if not self.busy:
            self.uncommitted = not self.uncommitted
            self.show()

    def do_commit(self):
        message = self.query_one("#message", Input).value.strip()
        if not message:
            self.app.say("Write a commit message first.", "warning")
            return

        def confirm(planned):
            if not planned:
                self.app.say("Nothing to commit.")
                return
            later = "\nThe clone has changed since you looked: only what you saw is committed." if planned["later"] else ""
            self.ask("\n".join(["Commit this in the clone?", *gitflow.file_lines(planned["files"])]) + later,
                     [("commit", "Commit")],
                     lambda _: self.change(lambda folder, name: gitflow.commit(folder, name, planned, message),
                                           lambda made: f"Committed {made[:10]} in the clone."))
        self.work(gitflow.pending, confirm)

    def do_discard(self):
        def confirm(found):
            if not found["files"]:
                self.app.say("Nothing uncommitted.")
                return
            listed = [f"  {code} {path}" for code, path in found["files"]]
            self.ask("\n".join(["Drop this from the clone? A copy stays in your repository.", *listed]),
                     [("discard", "Discard")],
                     lambda _: self.change(gitflow.discard, lambda ref: f"Dropped. Copy: {ref}"))
        self.work(gitflow.status, confirm)

    def do_sync(self):
        def chosen(how):
            self.change(lambda folder, name: gitflow.sync(folder, name, how == "merge"),
                        lambda count: f"The clone got {count} of your commits.")
        self.ask("Bring your new commits into the clone?",
                 [("forward", "Fast-forward"), ("merge", "Merge if needed")], chosen)

    def do_apply(self):
        def confirm(planned):
            if not planned:
                self.app.say("Your branch already has the agent's commits.")
                return
            branch = f"dr-tako/{planned['name']}"

            def chosen(how):
                self.change(lambda folder, name: gitflow.apply(folder, planned, how, branch),
                            lambda _: f"Done: {planned['commit'][:10]}.")
            self.ask(gitflow.plan_text(planned) + f"\n\n“Make a branch” makes {branch} and leaves your files alone.",
                     [("merge", "Merge"), ("pick", "Cherry-pick"), ("branch", "Make a branch")], chosen)
        self.work(gitflow.plan_apply, confirm)

    def do_push(self):
        def confirm(planned):
            if not planned:
                self.app.say("origin already has these commits.")
                return

            def chosen(how):
                def send(folder, name):
                    gitflow.push(folder, planned)
                    return gitflow.pull_request(planned) if how == "pr" else f"Pushed to {planned['branch']}."
                self.change(send, lambda said: said)
            self.ask(gitflow.push_text(planned), [("push", "Push"), ("pr", "Push and open a PR")], chosen)
        self.work(gitflow.plan_push, confirm)
