"""Where the lab's code is, and where your data lives: AGENTLAB_HOME, by default ~/.agentlab."""
import json
import os
from pathlib import Path
import shutil
import tempfile

PACKAGE = Path(__file__).resolve().parent
SOURCE = PACKAGE.parent  # a source checkout when it holds pyproject.toml, else site-packages
DEFAULT_HOME = Path("~/.agentlab").expanduser().resolve()
HOME = Path(os.environ.get("AGENTLAB_HOME") or DEFAULT_HOME).expanduser().resolve()
CONFIG = HOME / "lab.json"
STATE = HOME / "state"
RUN = HOME / "run"
LOGS = HOME / "logs"
SECRETS = HOME / "secrets"

def code():
    """The folder holding the lab's code, which no sandbox may write to."""
    return SOURCE if (SOURCE / "pyproject.toml").is_file() else PACKAGE

def _adopt(server):
    """A server command from the old layout, where "./x" meant the source folder."""
    command = server.get("command")
    if command is None:
        return server
    if command == ["python3", "./servers/openalex.py"]:
        return {"command": ["python3", "-I", "-m", "agentlab.servers.openalex"]}
    return {"command": [str(SOURCE / item[2:]) if item.startswith("./") else item for item in command]}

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
    """On first use, fill the data folder: copy what an earlier version kept in the source folder, else start
    from the default settings. Nothing is moved or deleted. Only the default folder is filled from the old layout:
    a folder you name starts empty, whatever the source folder still holds."""
    if "," in str(HOME):
        raise ValueError("AGENTLAB_HOME may not contain a comma.")
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if config.exists():
        return
    old = SOURCE / "lab.json"
    if HOME != DEFAULT_HOME or not (old.is_file() and (SOURCE / "pyproject.toml").is_file()):
        shutil.copyfile(PACKAGE / "default-lab.json", config)
        (HOME / "choose-model").touch()  # `agentlab run` asks which model to use
        print(f"Created {config} with the default settings.")
        return
    if (SOURCE / "run" / "session.json").exists():
        raise ValueError(f"{SOURCE}/run/session.json records a session of the previous version. Stop its sandbox "
                         "with `sbx stop`, delete that file, and run this again.")
    for source, target in (("logs", "logs"), ("secrets", "secrets")):
        if (SOURCE / source).is_dir():
            shutil.copytree(SOURCE / source, HOME / target, dirs_exist_ok=True)
    # halted-by-stop goes with the database: it says that a halt in it was made by `stop`, not by hand.
    for source, target in ((".state/lab.sqlite", "state/lab.sqlite"), ("run/halted-by-stop", "run/halted-by-stop"),
                           ("run/resources.json", "run/resources.json"),
                           ("monitoring/.grafana-password", "grafana-password")):
        if (SOURCE / source).is_file() and not (HOME / target).exists():
            (HOME / target).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(SOURCE / source, HOME / target)
    document = json.loads(old.read_text(encoding="utf-8"))
    document["servers"] = {name: _adopt(server) for name, server in document.get("servers", {}).items()}
    # Written last: an interrupted copy is repeated at the next run.
    config.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(f"Copied your settings and data to {HOME}. The files in {SOURCE} are no longer used.")
