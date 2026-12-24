"""Where the lab's code is, and where your data lives: DR_TAKO_HOME, by default ~/.dr-tako."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

PACKAGE = Path(__file__).resolve().parent
SOURCE = PACKAGE.parent  # a source checkout when it holds pyproject.toml, else site-packages
DEFAULT_HOME = Path("~/.dr-tako").expanduser().resolve()
HOME = Path(os.environ.get("DR_TAKO_HOME") or DEFAULT_HOME).expanduser().resolve()
OLD_HOME = Path("~/.agentlab").expanduser().resolve()  # the data folder under the earlier name, Agent Lab
CONFIG = HOME / "lab.json"
STATE = HOME / "state"
RUN = HOME / "run"
LOGS = HOME / "logs"
SECRETS = HOME / "secrets"

def code():
    """The folder holding the lab's code, which no sandbox may write to."""
    return SOURCE if (SOURCE / "pyproject.toml").is_file() else PACKAGE

def write_atomic(path, text):
    """Replace a file in one step, readable by you only: a reader sees the old text or the new, never a part.
    A link is followed, so a settings file kept elsewhere stays there."""
    path = Path(os.path.realpath(path))
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

def prepare(config):
    """On first use, fill the data folder: copy what was kept under the earlier name, else start from the default
    settings. Nothing is moved or deleted. Only the default folder is filled from the old one: a folder you name
    starts empty. The records of old sandboxes (run/) are not copied: new sandboxes are made."""
    if "," in str(HOME):
        raise ValueError("DR_TAKO_HOME may not contain a comma.")
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if config.exists():
        return
    old = OLD_HOME / "lab.json"
    if HOME != DEFAULT_HOME or not old.is_file():
        shutil.copyfile(PACKAGE / "default-lab.json", config)
        (HOME / "choose-model").touch()  # `dr-tako run` asks which model to use
        print(f"Created {config} with the default settings.")
        return
    for folder in ("projects", "logs", "secrets"):
        if (OLD_HOME / folder).is_dir():
            shutil.copytree(OLD_HOME / folder, HOME / folder, dirs_exist_ok=True)
    # halted-by-stop goes with the database: it says that a halt in it was made by `stop`, not by hand.
    for name in ("ui.json", "grafana-password", "run/halted-by-stop"):
        if (OLD_HOME / name).is_file() and not (HOME / name).exists():
            (HOME / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(OLD_HOME / name, HOME / name)
    database, target = OLD_HOME / "state" / "lab.sqlite", HOME / "state" / "lab.sqlite"
    if database.is_file() and not target.exists():
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        partial = target.with_name("lab.sqlite.copying")
        partial.unlink(missing_ok=True)
        source, copy = sqlite3.connect(database), sqlite3.connect(partial)
        try:
            source.backup(copy)  # with what is still in its journal
        finally:
            source.close()
            copy.close()
        partial.chmod(0o600)
        os.replace(partial, target)
    document = json.loads(old.read_text(encoding="utf-8"))
    for server in document.get("servers", {}).values():
        if "command" in server:
            server["command"] = ["dr_tako.servers.openalex" if item == "agentlab.servers.openalex" else item
                                 for item in server["command"]]
    # Written last: an interrupted copy is repeated at the next run.
    write_atomic(config, json.dumps(document, indent=2) + "\n")
    print(f"Copied your settings and history from {OLD_HOME} to {HOME}. {OLD_HOME} is left as it is.")
