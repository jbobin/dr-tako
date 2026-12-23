"""Small pieces shared by the screens of the full-screen interface."""
import sqlite3
import subprocess

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Static

# Without a lab.json that works, or with sbx unwell, the screen says so and stays open.
PROBLEMS = (ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError)

def clean(value):
    """Text from agents, folder names and programs: nothing in it may act on the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(value))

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

class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

class Choice(Dialog):
    """A question with one button per answer. The first button, which has the focus, changes nothing."""
    AUTO_FOCUS = "#cancel"

    def __init__(self, question, *answers):
        super().__init__()
        self.question, self.answers = question, answers

    def compose(self):
        with Vertical(classes="box"):
            with VerticalScroll():
                yield Static(clean_lines(self.question), markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                for ident, label in self.answers:
                    yield Button(label, id=ident, variant="warning")

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(None if event.button.id == "cancel" else event.button.id)

def clean_lines(text):
    return "\n".join(map(clean, text.split("\n")))
