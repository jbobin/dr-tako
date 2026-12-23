"""The catalogue of configuration examples in the settings editor: a list by group, and what each one does."""
from rich.text import Text
from textual.containers import Horizontal
from textual.containers import VerticalScroll
from textual.widgets import Markdown
from textual.widgets import OptionList
from textual.widgets import Static
from textual.widgets.option_list import Option

from agentlab import configure

FIELDS = (("gives", "Gives"), ("opens", "Opens"), ("risk", "Risk"), ("change", "Change first"))

class Catalogue(Horizontal):
    def __init__(self):
        super().__init__(id="catalogue")
        self.examples = {example["name"]: example for example in configure.examples()}
        self.chosen = None

    def compose(self):
        options, group = [], None
        for example in self.examples.values():
            if example["group"] != group:
                group = example["group"]
                options.append(Option(group.upper(), disabled=True))
            options.append(Option(f" {example['title']}", id=example["name"]))
        options.append(Option("GUIDE", disabled=True))
        options += [Option(f" {title}", id=name) for name, title in configure.GUIDES.items()]
        yield OptionList(*options, id="examples-list")
        with VerticalScroll(id="details"):
            yield Static(id="detail", markup=False)
            # The guide's links point inside the source folder, so they are not opened.
            yield Markdown(id="guide-text", open_links=False)

    def on_mount(self):
        options = self.query_one(OptionList)
        options.highlighted = options.get_option_index("project-pip")

    def on_option_list_option_highlighted(self, event):
        event.stop()
        self.chosen = self.examples.get(event.option.id)
        guide = event.option.id in configure.GUIDES
        self.query_one("#detail").display = not guide
        self.query_one("#guide-text").display = guide
        if guide:
            self.query_one(Markdown).update(configure.guide_text(event.option.id))
        else:
            text = Text.assemble((self.chosen["title"], "bold underline"), "\n\n")
            for key, label in FIELDS:
                text.append_text(Text.assemble((f"{label}: ", "bold"), self.chosen[key], "\n"))
            # The project's own line is filled in when the example is added, so it is not shown.
            lines = (line for line in self.chosen["body"].splitlines() if configure.PLACEHOLDER + '",' not in line
                     or '"project"' not in line)
            text.append("\n" + "\n".join(lines))
            self.query_one("#detail", Static).update(text)
        self.query_one("#details").scroll_home(animate=False)
        # Only a project example can go into the project's file.
        self.screen.query_one("#use").disabled = not (self.chosen and self.chosen["addable"])
