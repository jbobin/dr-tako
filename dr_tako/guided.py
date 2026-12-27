"""What the guided mode offers and what it comes to. No screen here: it builds the same project settings and the
same `dr-tako run` as by hand, and says in plain words what they give."""
import copy
import json
import secrets
import sqlite3
import subprocess
import time
from pathlib import Path

from dr_tako import configure
from dr_tako import doctor
from dr_tako import paths
from dr_tako import reconcile
from dr_tako import sandboxes
from dr_tako import session
from dr_tako import settings
from dr_tako import skills
from dr_tako import summary
from dr_tako import wizard

PROBLEMS = (ValueError, OSError, KeyError, sqlite3.Error, subprocess.SubprocessError)
ROOT = Path.home() / "Dr-Tako"  # the folders the lab makes for a beginner

# id -> (title, what it means, how the folder is shared)
TASKS = {
    "try": ("Try it safely", "On a small sample project the lab makes. Nothing of yours is involved.", "rw"),
    "research": ("Research and bibliography", "Find papers with tools that ask you first; notes and BibTeX go in "
                 "~/Dr-Tako/research. No internet in its workspace.", "rw"),
    "look": ("Look at my project", "The assistant can read one folder you choose, and cannot change it.", "ro"),
    "work": ("Work on my project", "On a folder of yours, which it only reads unless you allow changes. It can write in "
             "a second folder, to run tests for instance.", "ro"),
    "python": ("Python project", "It changes the folder you choose, and can download Python and its packages.", "rw"),
    "rust": ("Rust project", "It changes the folder you choose, and can download Rust and its crates.", "rw"),
    "data": ("Analyse private data", "It reads the folder you choose and writes to ~/Dr-Tako/results. Local model "
             "only: nothing leaves this computer.", "ro"),
    "copy": ("Work on a copy of my project", "It changes its own copy of your Git project. You read what it did, then "
             "keep it or throw it away. It can read every file in the folder.", "clone"),
}
CHOSEN = ("look", "work", "copy", "python", "rust", "data")  # tasks on a folder of yours
CODING = ("python", "rust")
GITHUB = (*CODING, "copy", "work")  # tasks the GitHub tick boxes apply to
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
    if task == "try" and not any(folder.iterdir()):
        write_sample(folder)
    return str(folder.resolve())

def work_folder(text, project):
    """The second folder of the task "work", made if only its last part is missing. It may not hold the project: the
    assistant could then change the project through it."""
    folder = Path(text).expanduser()
    if not (folder.is_absolute() and folder.parent.is_dir()):
        raise ValueError("Give the full path of the work folder, in a folder that exists.")
    folder = folder.resolve()
    if settings.inside(Path(project), folder):
        raise ValueError(f"The work folder may not be the project or hold it. Give another one, such as "
                         f"{Path(project).with_name(Path(project).name + '-work')}")
    made = not folder.exists()
    if made:
        folder.mkdir()
    try:
        return settings.shared_folder(f"{folder}:rw", settings.load()["servers"])[0]
    except ValueError:
        if made:
            folder.rmdir()
        raise

def write_sample(folder):
    for name, text in SAMPLE.items():
        (folder / name).write_text(text, encoding="utf-8")

def demo_used():
    """Does the demo folder hold anything but the sample as it was made?"""
    folder = ROOT / "demo"
    try:
        return ({entry.name for entry in folder.iterdir()} != set(SAMPLE)
                or any((folder / name).read_text(encoding="utf-8") != text for name, text in SAMPLE.items()))
    except (OSError, UnicodeError):
        return folder.exists()

def fresh_demo(folder):
    """Move an earlier demo aside, so that "nothing of yours" stays true. Not while an assistant is working in it."""
    folder = Path(folder)
    if not demo_used() or any(m.get("project") == str(folder) for m in session.sessions()):
        return
    aside = folder.with_name(f"demo-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}")
    folder.rename(aside)
    folder.mkdir()
    write_sample(folder)

def access(task, document, github, packages=(), work=None):
    """Every access a task uses, so that nothing an earlier one left in the folder's settings stays."""
    egress = list(dict.fromkeys(site for language in packages for site in SITES[language]))
    folders = [f"{work}:rw"] if work else []
    if task in GITHUB and "public" in github:
        egress.append("github.com:443")
    if task in CODING:
        servers = ["github"] if "mine" in github else []
    elif task == "research":
        servers = list(configure.BUNDLED_SERVERS)
    elif task == "data":
        results = ROOT / "results"
        results.mkdir(parents=True, exist_ok=True)
        servers, folders = [], [f"{results.resolve()}:rw"]
    else:
        servers = [name for name in settings.offered(document["servers"], None) if name != "github"]
        servers += ["github"] if task in GITHUB and "mine" in github else []
    return {"egress": egress, "folders": folders, "servers": servers}

class Changed(ValueError):
    """What was shown is no longer what would start. `planned` is what would."""
    def __init__(self, planned):
        super().__init__("Settings changed since this was shown: read it again.")
        self.planned = planned

def plan(task, choice, chosen=None, github=(), options=None, new=None):
    """Everything a start needs, checked, with nothing saved yet. `github`: "public" and "mine", for the tasks in GITHUB.
    `options`, for "work": "change" the project, a "work" folder, and the "packages" it may download."""
    _, agent, engine, model = choice
    if task == "data" and (engine not in settings.LOCAL_ENGINES or settings.leaves_computer("x.model", model)):
        raise ValueError("Private data analysis needs a model on this computer: go back and choose one.")
    share, folder = TASKS[task][2], task_folder(task, chosen)
    packages, work = [task] if task in CODING else [], None
    if task == "work":
        options = options or {}
        share = "rw" if options.get("change") else "ro"
        packages = [language for language in CODING if language in options.get("packages", ())]
        work = work_folder(options["work"], folder) if options.get("work") else None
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
    values = {"kit_hosts": "block", **values, **access(task, document, github, packages, work)}
    box = session.chosen_box(document, agent, project=folder, share=share, extra=values)
    network = reconcile.network_state()
    if task == "data" and network[0] != "verified":
        raise ValueError("Private data analysis needs a network known to be closed. " + reconcile.global_warning())
    if network[0] == "unknown" and box["kit_hosts"] == "block":
        raise ValueError(reconcile.global_warning())
    new = [name for name in values["servers"] if name not in document["servers"]] if new is None else new
    return {"task": task, "agent": agent, "folder": folder, "share": share, "values": values, "new": new,
            "asked": (task, choice, chosen, github, options),
            "expect": summary.fingerprint(document, box, agent, folder, network, new),
            "preview": preview(document, box, agent, task, network, packages, work),
            "args": ["run", agent, f"--{share}", "--no-grafana"]}

def kit_hosts(agent, box):
    """The sites the agent's kit opens, known once a sandbox with these settings exists."""
    try:
        name = sandboxes.resource_name(agent, box)
        return sandboxes.kit_allowed(name) if name in sandboxes.listing() else []
    except PROBLEMS:
        return []

def tool_lines(document, box, agent):
    """One line a server: what runs without asking is named."""
    found = summary.tools(box, agent, document)
    lines = []
    for server in document["servers"] if box["servers"] is None else box["servers"]:
        if server not in document["servers"]:  # added at Start, each tool asking
            note = " reading and writing; deleting and merging are blocked" if server == "github" else ""
            lines.append(f"  {server}: asks you before each use.{note and ' It is' + note + '.'}")
            continue
        modes = {name: mode for owner, name, mode in found if owner == server}
        free = [name for name, mode in modes.items() if mode == "allow"]
        asks = "approval" in modes.values()
        if free:
            lines.append(f"  {server}: runs {', '.join(free)} without asking you"
                         + ("; asks you for the others." if asks else "."))
        elif asks:
            lines.append(f"  {server}: asks you before each use.")
    return lines or ["  none"]

def preview(document, box, agent, task=None, network=("verified", []), packages=(), work=None):
    """What the assistant will be able to do, from the settings as they will be used."""
    lines = [f"Your assistant: {ASSISTANTS[agent]}, in an isolated workspace.", "", "Your files:"]
    for entry in box["folders"]:
        path, access = entry.rsplit(":", 1)
        how = {"ro": "can read", "rw": "can read AND CHANGE", "clone": "works on a separate copy of"}[access]
        lines.append(f"  It {how} {path}")
    if not box["folders"]:
        lines.append("  It cannot see any of your files.")
    if box.get("skills") and agent in skills.DESTINATIONS:
        lines.append(f"  It is given a copy of your skills in {box['skills']}.")
    lines += ["", "Your text and what it reads are sent to:",
              f"  {summary.destination(box, document) or 'nowhere: the model runs on this computer'}."]
    sites = list(box["egress"])
    lines += ["", "Websites it may open:"]
    if box["kit_hosts"] == "keep":
        kit = kit_hosts(agent, box)
        if kit:
            sites += kit
        else:
            sites.append("those built into its kit")
            lines.append("  Its kit decides which: several AI providers, GitHub and npm are usually among them.")
            lines.append("  It can use a key sbx holds for them. The exact list is shown once the workspace exists.")
    lines.append(f"  {', '.join(sites) or 'none of its own choosing'}")
    if network[1]:
        lines += [f"  Also opened by sbx's own global rules (`sbx policy ls`): {', '.join(network[1])}"]
    lines += ["", "Extra tools:", *tool_lines(document, box, agent)]
    if work:
        lines += ["", "Tell it where to work:"]
        if box["folders"][0].endswith(":ro"):
            lines.append(f"  Copy the project into {work} and run the tests there.")
        else:
            lines.append(f"  Run the tests in {work}.")
    if packages:
        lines += ["", "What it downloads is other people's code. Ask it first to install what it needs:",
                  f"  sudo apt-get update && sudo apt-get install -y {' '.join(INSTALL[p] for p in packages)}"]
    if task in GITHUB and "github.com:443" in box["egress"] and holds_github_key():
        lines += ["", "WARNING: sbx holds a GitHub key: the assistant could also push and change things on",
                  "github.com without asking you. To prevent it: sbx secret rm github"]
    if task == "try" and demo_used():
        lines += ["", "It starts from a fresh sample: what is in the demo folder now is moved to a demo-<date> folder."]
    lines += ["", "Saved for this folder once the assistant has started."]
    if box["ports"]:
        lines += ["", f"This computer can open what it serves on port {', '.join(map(str, box['ports']))}."]
    return "\n".join(lines)

def holds_github_key():
    try:
        return sandboxes.has_secret("github")
    except PROBLEMS:
        return False

def prepare(planned):
    """At Start: check that what was shown still holds, add the servers it named, and hand the choice to `run`.
    Returns the arguments of `run`. Nothing is saved for the folder until the assistant has started."""
    again = plan(*planned["asked"], new=planned["new"])
    if again["expect"] != planned["expect"]:
        raise Changed(plan(*planned["asked"]))
    for name in planned["values"]["servers"]:
        if name in configure.BUNDLED_SERVERS:
            configure.connect(name)
    again = plan(*planned["asked"], new=planned["new"])
    if again["expect"] != planned["expect"]:
        raise Changed(plan(*planned["asked"]))
    if planned["task"] == "try":
        fresh_demo(planned["folder"])
    document, folder, agent = settings.load(), planned["folder"], planned["agent"]
    box = session.chosen_box(document, agent, project=folder, share=planned["share"], extra=planned["values"])
    expect = summary.fingerprint(document, box, agent, folder, reconcile.network_state())
    paths.RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
    handoff = paths.RUN / f"plan-{secrets.token_hex(8)}.json"
    paths.write_atomic(handoff, json.dumps({"agent": agent, "folder": folder, "values": planned["values"],
                                            "expect": expect}))
    return [*planned["args"], "--plan", str(handoff)]

def save(folder, agent, values):
    """Keep the choice in the folder's project settings, where the expert screen shows and edits it."""
    original = settings.load_project(folder)
    document = copy.deepcopy(original)
    document.setdefault("sandboxes", {}).setdefault(agent, {}).update(values)
    if document != original:
        document = configure.check_project(folder, json.dumps(document))
        configure.save_project_edit(folder, original, document)

def shared_as(manifest):
    """How the running assistant has its project folder: "ro", "rw", "clone", or None."""
    project = manifest.get("project")
    for entry in manifest["resources"][0]["box"]["folders"]:
        path, access = entry.rsplit(":", 1)
        if project and Path(path).resolve() == Path(project):
            return access
    return None

def reach(manifest, document):
    """What the running assistant can reach, as the rows of `summary.rows`."""
    record = manifest["resources"][0]
    return summary.rows(record["box"], record["agent"], document, manifest.get("grants", []),
                        manifest.get("project"), record.get("kit", ()))

def switch(manifest, document):
    """Start the same assistant again with its project read only instead of read and write, or the reverse. Returns
    (new share, arguments to stop it, arguments to start it). Checked here, before anything is stopped."""
    record, project = manifest["resources"][0], manifest.get("project")
    share = {"ro": "rw", "rw": "ro"}.get(shared_as(manifest))
    if not share:
        raise ValueError("Only a project shared read only or read and write can be switched.")
    made = session.origins().get(record["name"], {})
    model, network, skills = made.get("model"), made.get("network"), made.get("skills")
    session.chosen_box(document, record["agent"], model, network, project=project, share=share)
    run = ["run", record["agent"], f"--{share}", *(["--model", model] if model else []),
           *(["--network", network] if network else []), *([] if manifest["monitoring"] else ["--no-grafana"]),
           *(["--skills", skills] if skills else [])]
    return share, ["stop", "--session", manifest["id"]], run

QUOTED = 300  # characters of an agent's text in a question; more would push the rest out of view

def quoted(value):
    """What an agent wrote, on one line and in quotes: it cannot pass for the lab's own words, nor hide its end."""
    text = json.dumps(value, ensure_ascii=False)
    if len(text) <= QUOTED:
        return f"  {text}"
    return (f"  {text[:QUOTED]}…\n\nWARNING: only the first {QUOTED} of {len(text)} characters are shown. Read them all "
            "under Technical details before you allow it.")

def describe_request(row):
    """A waiting request in plain words. Fixed sentences first, then what the agent wrote."""
    server, _, tool = row["tool"].partition("__")
    args = row["args"] if isinstance(row["args"], dict) else {}
    if row["tool"] == "openalex__search_works":
        return ("Your assistant wants to search OpenAlex for papers. These words will be sent to OpenAlex:\n\n"
                + quoted(args.get("query", "")))
    if row["tool"] == "openalex__get_work":
        return ("Your assistant wants to look up one paper. This identifier will be sent to OpenAlex:\n\n"
                + quoted(args.get("id", "")))
    return (f"Your assistant wants to use the tool “{tool or server}” of “{server}”.\n\n"
            "What it sends is under Technical details.")
