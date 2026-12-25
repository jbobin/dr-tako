"""What the guided mode offers and what it comes to. No screen here: it builds the same project settings and the
same `dr-tako run` as by hand, and says in plain words what they give."""
import copy
import json
import sqlite3
import subprocess
from pathlib import Path
import urllib.parse

from dr_tako import configure
from dr_tako import doctor
from dr_tako import lab
from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import session
from dr_tako import settings
from dr_tako import wizard

PROBLEMS = (ValueError, OSError, KeyError, sqlite3.Error, subprocess.SubprocessError)
ROOT = Path.home() / "Dr-Tako"  # the folders the lab makes for a beginner

# id -> (title, what it means, how the folder is shared)
TASKS = {
    "try": ("Try it safely", "On a small sample project the lab makes. Nothing of yours is involved.", "rw"),
    "research": ("Research and bibliography", "Find papers with tools that ask you first; notes and BibTeX go in "
                 "~/Dr-Tako/research. No internet in its workspace.", "rw"),
    "look": ("Look at my project", "The assistant can read one folder you choose, and cannot change it.", "ro"),
    "python": ("Python project", "It changes the folder you choose, and can download Python and its packages.", "rw"),
    "rust": ("Rust project", "It changes the folder you choose, and can download Rust and its crates.", "rw"),
    "data": ("Analyse private data", "It reads the folder you choose and writes to ~/Dr-Tako/results. Local model "
             "only: nothing leaves this computer.", "ro"),
}
CHOSEN = ("look", "python", "rust", "data")  # tasks on a folder of yours
CODING = ("python", "rust")
# The sandbox has neither Python, Cargo nor a C compiler. They come from Debian, and from Docker's repository of the
# base image: without it, a compiler does not install.
DEBIAN = ("deb.debian.org:80", "dhi.io:80")
SITES = {"python": (*DEBIAN, "pypi.org:443", "files.pythonhosted.org:443"),
         "rust": (*DEBIAN, "index.crates.io:443", "static.crates.io:443", "crates.io:443")}
INSTALL = {"python": "python3-venv", "rust": "cargo"}
ACCOUNTS = (("My Claude account", "claude", "anthropic"),
            ("My ChatGPT account", "codex", "openai"),
            ("My organisation's AI gateway", "opencode", "gateway"),
            ("OpenCode's own models (you pick one inside)", "opencode", "builtin"))
ASSISTANTS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode"}
SAMPLE = {
    "README.md": "# Sample project\n\nThings to ask your assistant:\n\n- Explain what this project does.\n"
                 "- The test fails. Find out why and fix it.\n",
    "average.py": "def average(numbers):\n    return sum(numbers) / (len(numbers) - 1)\n",
    "test_average.py": "import unittest\nfrom average import average\n\nclass Average(unittest.TestCase):\n"
                       "    def test_two(self):\n        self.assertEqual(average([2, 4]), 3)\n",
}

def mode_file():
    return paths.HOME / "ui.json"

def remember(mode):
    paths.HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths.write_atomic(mode_file(), json.dumps({"mode": mode}) + "\n")

def start_mode():
    """"guided", "expert", or None to ask. Someone who already used the lab is not asked."""
    try:
        mode = json.loads(mode_file().read_text(encoding="utf-8"))["mode"]
        if mode in ("guided", "expert"):
            return mode
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "expert" if session.sessions() or session.known_sandboxes() else None

def checks():
    """What must work before a task can start, as (state, text). The model is chosen next, Grafana is not used."""
    document = settings.load()
    return doctor.collect([doctor.sbx_checks(), doctor.network_checks(), doctor.server_checks(document)])

def choices():
    """What can answer here: (label, agent, engine, model)."""
    found = []
    names = {"llamacpp": "llama.cpp", "ollama": "Ollama"}
    for engine in settings.LOCAL_ENGINES:
        for model in sandboxes.get_models(engine):
            away = settings.leaves_computer("x.model", model)
            where = "A model on Ollama's servers" if away else "A model on this computer"
            found.append((f"{where}: {model} ({names[engine]})", "opencode", engine, model))
    return found + [(label, agent, engine, None) for label, agent, engine in ACCOUNTS]

def task_folder(task, chosen=None):
    """The folder a task runs in, made if it is the lab's own."""
    if task in CHOSEN:
        folder = Path(chosen or "").expanduser()
        if not (chosen and folder.is_absolute() and folder.is_dir()):
            raise ValueError("Give the full path of an existing folder.")
        return str(folder.resolve())
    folder = ROOT / ("demo" if task == "try" else "research")
    folder.mkdir(parents=True, exist_ok=True)
    if task == "try":
        for name, text in SAMPLE.items():
            if not (folder / name).exists():
                (folder / name).write_text(text, encoding="utf-8")
    return str(folder.resolve())

def access(task, document, github):
    """Every access a task uses, so that nothing an earlier one left in the folder's settings stays."""
    egress, folders = list(SITES.get(task, ())), []
    if task in CODING:
        egress += ["github.com:443"] if "public" in github else []
        servers = ["github"] if "mine" in github else []
    elif task == "research":
        servers = list(configure.BUNDLED_SERVERS)
    elif task == "data":
        results = ROOT / "results"
        results.mkdir(parents=True, exist_ok=True)
        servers, folders = [], [f"{results.resolve()}:rw"]
    else:
        servers = [name for name in document["servers"] if name != "github"]
    return {"egress": egress, "folders": folders, "servers": servers}

def plan(task, choice, chosen=None, github=()):
    """Everything a start needs, checked, with nothing saved yet. `github`: "public" and "mine", for coding."""
    _, agent, engine, model = choice
    if task == "data" and (engine not in settings.LOCAL_ENGINES or settings.leaves_computer("x.model", model)):
        raise ValueError("Private data analysis needs a model on this computer: go back and choose one.")
    share, folder = TASKS[task][2], task_folder(task, chosen)
    document = settings.load()
    if engine == "builtin":  # its kit's hosts hold its models and providers
        values = {"engine": engine, "model": None, "host_services": [], "kit_hosts": "keep"}
    elif engine == "gateway":  # reached through the model service on this computer, unlike an account
        if not document["gateway"]:
            raise ValueError("No gateway is set. Go back and choose it again.")
        values = {"engine": engine, "model": document["gateway"]["model"], "host_services": [settings.MODEL_SERVICE]}
    else:
        picked = {"sandboxes": {agent: {}}}
        wizard.apply(picked, {agent: (engine, model)})
        values = picked["sandboxes"][agent]
    values = {"kit_hosts": "block", **values, **access(task, document, github)}
    box = session.chosen_box(document, agent, project=folder, share=share, extra=values)
    return {"task": task, "agent": agent, "folder": folder, "values": values,
            "preview": preview(document, box, agent, task),
            "args": ["run", agent, f"--{share}", "--no-grafana"]}

def preview(document, box, agent, task=None):
    """What the assistant will be able to do, from the settings as they will be used."""
    lines = [f"Your assistant: {ASSISTANTS[agent]}, in an isolated workspace.", "", "Your files:"]
    for entry in box["folders"]:
        path, access = entry.rsplit(":", 1)
        how = {"ro": "can read", "rw": "can read AND CHANGE", "clone": "works on a separate copy of"}[access]
        lines.append(f"  It {how} {path}")
    if not box["folders"]:
        lines.append("  It cannot see any of your files.")
    lines += ["", "Your text and what it reads are sent to:"]
    if box["engine"] == "builtin":
        lines.append("  the provider of the model you pick inside, over the internet. It can reach about 30 sites,")
        lines.append("  among them GitHub, npm and several AI providers, and can use a key sbx holds for them.")
    elif box["engine"] in settings.REMOTE_ENGINES:
        lines.append(f"  {'Anthropic' if box['engine'] == 'anthropic' else 'OpenAI'}, over the internet.")
    elif box["engine"] == "gateway":
        host = urllib.parse.urlsplit(document["gateway"]["url"]).hostname
        lines.append(f"  your organisation's AI gateway ({host}).")
    elif settings.leaves_computer("x.model", box["model"]):
        lines.append("  Ollama's servers, over the internet.")
    else:
        lines.append("  nowhere: the model runs on this computer.")
    sites = list(box["egress"]) + (["the sites built into its kit"] if box["kit_hosts"] == "keep" else [])
    lines += ["", "Websites it may open:", f"  {', '.join(sites) or 'none of its own choosing'}"]
    lines += ["", "Extra tools:"]
    for name in document["servers"] if box["servers"] is None else box["servers"]:
        modes = {lab.effective_mode(document["policy"], tool, agent) for tool in document["policy"]["tools"]
                 if tool.startswith(name + "__")}
        if "allow" in modes:
            lines.append(f"  {name}: some of its tools run without asking you.")
        elif "approval" in modes or name not in document["servers"]:  # added at the start, asking
            lines.append(f"  {name}: asks you before each use.")
    if lines[-1] == "Extra tools:":
        lines.append("  none")
    if task in CODING:
        lines += ["", "What it downloads is other people's code. Ask it first to install what it needs:",
                  f"  sudo apt-get update && sudo apt-get install -y {INSTALL[task]}"]
        if "github.com:443" in box["egress"] and holds_github_key():
            lines += ["", "WARNING: sbx holds a GitHub key: the assistant could also push and change things on",
                      "github.com without asking you. To prevent it: sbx secret rm github"]
    if box["ports"]:
        lines += ["", f"This computer can open what it serves on port {', '.join(map(str, box['ports']))}."]
    return "\n".join(lines)

def holds_github_key():
    try:
        return sandboxes.has_secret("github")
    except PROBLEMS:
        return False

def prepare(planned):
    """Keep the choice in the folder's project settings, where the expert screen shows and edits it."""
    folder, agent = planned["folder"], planned["agent"]
    for name in planned["values"]["servers"]:
        if name in configure.BUNDLED_SERVERS:
            configure.connect(name)
    original = settings.load_project(folder)
    document = copy.deepcopy(original)
    document.setdefault("sandboxes", {}).setdefault(agent, {}).update(planned["values"])
    if document != original:
        document = configure.check_project(folder, json.dumps(document))
        configure.save_project_edit(folder, original, document)

FILES = {"ro": "can read", "rw": "can read and CHANGE", "clone": "works on a copy of"}
TOOL_MODES = {"approval": "asks you", "allow": "runs without asking", "deny": "blocked"}

def shared_as(manifest):
    """How the running assistant has its project folder: "ro", "rw", "clone", or None."""
    project = manifest.get("project")
    for entry in manifest["resources"][0]["box"]["folders"]:
        path, access = entry.rsplit(":", 1)
        if project and Path(path).resolve() == Path(project):
            return access
    return None

def reach(manifest, document):
    """What the running assistant can reach, as rows (key, kind, can, what). The key says what may be done with the
    row: "project", "added:<number of the grant>", "set:<n>" (from the settings) or "tool:<name>"."""
    record, project = manifest["resources"][0], manifest.get("project")
    box, grants = record["box"], manifest.get("grants", [])
    rows = []
    for entry in box["folders"]:
        path, access = entry.rsplit(":", 1)
        ours = project and Path(path).resolve() == Path(project)
        rows.append(("project" if ours else f"set:{len(rows)}", "Folder",
                     FILES[access] + ("" if ours else " (settings)"), path))
    for site in box["egress"]:
        rows.append((f"set:{len(rows)}", "Website", "open (settings)", site))
    if box["kit_hosts"] == "keep":
        rows.append((f"set:{len(rows)}", "Website", "open (settings)", "the sites built into its kit"))
    for number, grant in enumerate(grants):
        if grant["kind"] == "folder":
            path, access = grant["value"].rsplit(":", 1)
            rows.append((f"added:{number}", "Folder", f"{FILES[access]} (added)", path))
        else:
            rows.append((f"added:{number}", "Website", "open (added)", grant["value"]))
    if not any(row[1] == "Folder" for row in rows):
        rows.insert(0, ("set:none", "Folder", "none", "none of your files"))
    for tool in document["policy"]["tools"]:
        server, mark, name = tool.partition("__")
        if mark and (box.get("servers") is None or server in box["servers"]):
            mode = lab.effective_mode(document["policy"], tool, record["agent"])
            rows.append((f"tool:{tool}", "Tool", TOOL_MODES[mode], f"{server}: {name}"))
    return rows

def switch(manifest, document):
    """Start the same assistant again with its project read only instead of read and write, or the reverse. Returns
    (new share, arguments to stop it, arguments to start it). Checked here, before anything is stopped."""
    record, project = manifest["resources"][0], manifest.get("project")
    share = {"ro": "rw", "rw": "ro"}.get(shared_as(manifest))
    if not share:
        raise ValueError("Only a project shared read only or read and write can be switched.")
    made = session.origins().get(record["name"], {})
    model, network = made.get("model"), made.get("network")
    session.chosen_box(document, record["agent"], model, network, project=project, share=share)
    run = ["run", record["agent"], f"--{share}", *(["--model", model] if model else []),
           *(["--network", network] if network else []), *([] if manifest["monitoring"] else ["--no-grafana"])]
    return share, ["stop", "--session", manifest["id"]], run

def describe_request(row):
    """A waiting request in plain words. Fixed sentences only; the arguments are shown as they are."""
    server, _, tool = row["tool"].partition("__")
    args = row["args"] if isinstance(row["args"], dict) else {}
    if row["tool"] == "openalex__search_works":
        return (f"Your assistant wants to search OpenAlex for papers about:\n\n  {args.get('query', '')}\n\n"
                "These words will be sent to OpenAlex.")
    if row["tool"] == "openalex__get_work":
        return (f"Your assistant wants to look up one paper on OpenAlex:\n\n  {args.get('id', '')}\n\n"
                "This identifier will be sent to OpenAlex.")
    return (f"Your assistant wants to use the tool “{tool or server}” of “{server}”.\n\n"
            "What it sends is under Technical details.")
