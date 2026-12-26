"""Change lab.json: ask an LLM for a proposal, or push hand edits to a running lab."""
import copy
import getpass
import json
import subprocess
import os
from pathlib import Path
import re
import shlex

from dr_tako import assistant
from dr_tako import gateway
from dr_tako import sandboxes
from dr_tako import lab
from dr_tako import paths
from dr_tako import session
from dr_tako import settings

def apply_live(document):
    with session.lab_lock():  # it rewrites session records, which a start or a stop also writes
        return _apply_live(document)

def _apply_policy(document):
    with lab.database() as c:
        policy_revision, _ = lab.current_policy(c)
    lab.update_policy(document["policy"], policy_revision)

def _apply_live(document):
    """Apply what can change while running: permissions now, Grafana if it is up."""
    _apply_policy(document)
    return _apply_grafana(document)

def _apply_grafana(document):
    watched, grafana = [m for m in session.sessions() if m["monitoring"]], document["grafana"]
    if watched and grafana["enabled"] and any(grafana != m["grafana"] for m in watched):
        session.monitoring_up(grafana)
        for manifest in watched:
            session.save_manifest({**manifest, "grafana": grafana})
        return ["Permissions and Grafana applied."]
    return ["Permissions applied."]

def commit(document, expected):
    """Save lab.json and apply it, if it is still the one of revision `expected`. Returns what was done."""
    with session.lab_lock():
        return _commit(document, expected)

def _commit(document, expected):
    if settings.revision(settings.load()) != expected:
        raise ValueError("lab.json changed meanwhile. Nothing saved: try again.")
    previous = settings.PATH.read_text(encoding="utf-8")
    settings.save(document)
    try:
        _apply_policy(document)
    except Exception as error:
        paths.write_atomic(settings.PATH, previous)
        raise ValueError(f"The permissions could not be applied: {error}. Nothing saved.") from None
    try:
        return _apply_grafana(document)
    except Exception as error:  # the permissions already apply, so the file stays
        return [f"Permissions applied. Grafana could not be updated: {error}"]

def record(actor, action, detail):
    with lab.database() as c:
        lab.event(c, actor, action, detail)

def apply():
    """For a lab.json edited by hand."""
    document = settings.load()
    record("supervisor", "config_applied", {"source": "lab.json", "revision": settings.revision(document)})
    for line in apply_live(document):
        print(line)
    print("Sandbox and server changes take effect at the next start.")

def show(change, mark):
    print(f"  {mark}{change['path']}: {json.dumps(change['old'])} -> {json.dumps(change['new'])}")
    if change["leaves"]:
        print("         Your prompts and project data would be sent outside this computer.")

def ask(request, backend, confirm=input):
    """Show the assistant's proposal and save it only on an explicit yes."""
    current = settings.load()
    result = assistant.propose(request, current, backend)
    record("assistant", "proposed", {"backend": backend, "request": request, "changes": result["changes"]})
    if not result["changes"]:
        print("The assistant proposed no change.")
        return False
    for change in result["changes"]:
        show(change, "ACCESS " if change["sensitive"] else "       ")
    if confirm("Apply these changes? [y/N] ").strip().lower() != "y":
        print("Nothing saved.")
        return False
    lines = commit(result["config"], settings.revision(current))
    record("supervisor", "config_applied", {"changes": result["changes"]})
    for line in lines:
        print("Saved. " + line)
    if any(change["path"].startswith("sandboxes.") for change in result["changes"]):
        print("Sandbox changes take effect at the next start.")
    return True

# --- the interview ----------------------------------------------------------

# Not `skills`: it copies files of yours into a sandbox, so only you name the folder.
ASSISTED = tuple(field for field in settings.SANDBOX_FIELDS if field != "skills")
PROJECT_PATHS = tuple([f"defaults.{field}" for field in ASSISTED] +
                      [f"sandboxes.{agent}.{field}" for agent in settings.AGENTS for field in ASSISTED])

def set_path(document, path, value):
    *parents, key = path.split(".")
    target = document
    for part in parents:
        target = target.setdefault(part, {})
    target[key] = value

def propose_project(current, answer, lab_document):
    """A project document with the model's changes applied, or ValueError. Each agent's box is validated as `run` would."""
    changes = answer if isinstance(answer, list) else None
    if changes is None or len(changes) > assistant.MAX_CHANGES:
        raise ValueError("The assistant returned an unexpected structure.")
    proposed = copy.deepcopy(current)
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"path", "value"} or change["path"] not in PROJECT_PATHS:
            raise ValueError("The assistant tried to change an unknown setting.")
        set_path(proposed, change["path"], change["value"])
    for agent in settings.AGENTS:
        box = copy.deepcopy(lab_document["sandboxes"][agent])
        box.update(settings.overrides_in(proposed, agent))
        settings.validate_sandbox(agent, box, lab_document["servers"])
    return proposed

def accept(old, new, confirm):
    """Ask about the changes from `old` to `new`: ordinary ones together, each access change on its own."""
    changes = settings.diff(old, new)
    ordinary = [c for c in changes if not c["sensitive"]]
    chosen = []
    if ordinary:
        for c in ordinary:
            show(c, "       ")
        if confirm("Apply these changes? [y/N] ").strip().lower() == "y":
            chosen += ordinary
    for c in (c for c in changes if c["sensitive"]):
        show(c, "ACCESS ")
        if confirm("Allow this one? [y/N] ").strip().lower() == "y":
            chosen.append(c)
    result = copy.deepcopy(old)
    after = settings.leaves(new)
    for c in chosen:
        if c["path"] in after:
            set_path(result, c["path"], after[c["path"]])
    return result, chosen

def chat(backend="local", project=None, ask=input, confirm=input):
    """Interview you and save what you accept: to lab.json, or to this folder's project file when `project` is given.
    The model's replies are untrusted: validated, shown, and saved only item by item on your yes."""
    lab_document = settings.load()
    if project:
        current = settings.load_project(project)
        context = {"scope": "project", "project_folder": project, "settings": settings.leaves(current),
                   "allowed_project_paths": list(PROJECT_PATHS), "lab_settings": assistant.editable(lab_document, True)}
    else:
        current = lab_document
        context = {"scope": "lab", "settings": assistant.editable(current, True)}
    context.update(panel_titles=settings.panel_titles(), host_facts=sandboxes.discover())
    if backend == "claude":
        print("This sends the settings above, facts about this computer and everything you type to Anthropic, through `claude`.")
        if confirm("Continue? [y/N] ").strip().lower() != "y":
            print("Nothing sent.")
            return False
    print("Answer the questions; /quit stops with nothing saved. The assistant changes nothing itself: you decide at the end.")
    def listen(prompt):
        """One answer of 1 to 4000 characters, or None to stop."""
        while True:
            try:
                text = ask(prompt).strip()
            except (EOFError, KeyboardInterrupt):
                print("\nNothing saved.")
                return None
            if text == "/quit":
                print("Nothing saved.")
                return None
            if 0 < len(text) <= assistant.MAX_SAY:
                return text
            print("Write 1 to 4000 characters.")
    message = listen("What do you want to set up? (for example: Claude Code on my project, read only) ")
    if message is None:
        return False
    history, proposal = [], None
    for _ in range(assistant.MAX_TURNS):
        reply = None
        for attempt in range(2):
            try:
                reply = assistant.chat_turn(history, message, context, backend)
                break
            except ValueError as error:
                if attempt:
                    raise
                message += f"\n(Your last reply was refused: {error})"
        history += [{"role": "user", "content": assistant.user_content(history, message, context)},
                    {"role": "assistant", "content": json.dumps(reply)}]
        print(f"\nassistant> {reply['say']}")
        if reply["done"]:
            if not reply["changes"]:
                print("No change proposed.")
                return False
            try:
                proposal = (propose_project(current, reply["changes"], lab_document) if project
                            else assistant.apply_changes(current, {"changes": reply["changes"]}, access=True))
                break
            except ValueError as error:
                print(f"The lab refused that proposal: {error}")
                message = f"The lab refused your changes: {error}. Tell the user and fix it."
                continue
        message = listen("you> ")
        if message is None:
            return False
    if proposal is None:
        print("The conversation went on too long. Nothing saved.")
        return False
    record("assistant", "chat_proposed", {"backend": backend, "scope": "project" if project else "lab",
                                          "changes": settings.diff(current, proposal)})
    result, chosen = accept(current, proposal, confirm)
    if not chosen:
        print("Nothing saved.")
        return False
    if project:
        result = propose_project(result, [], lab_document)  # re-validated as it will be used
        with session.lab_lock():
            if settings.load_project(project) != current:
                raise ValueError("The project settings changed while you were deciding. Run it again.")
            saved = settings.save_project(project, result)
        print(f"Saved {saved}. It applies to a new sandbox at the next `dr-tako run` here.")
    else:
        for line in commit(result, settings.revision(current)):
            print("Saved. " + line)
        if any(c["path"].startswith("sandboxes.") for c in chosen):
            print("Sandbox changes take effect at the next start, in a new sandbox.")
    record("supervisor", "config_applied", {"changes": chosen, "scope": "project" if project else "lab"})
    return True

# --- ready-made servers ------------------------------------------------------

BUNDLED_SERVERS = ("openalex", "bibliography")
GITHUB_IMAGE = "ghcr.io/github/github-mcp-server"
GITHUB_SERVER = {"command": ["docker", "run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", GITHUB_IMAGE,
                             "stdio"]}
NEVER_BY_TOOL = r"delete|merge"  # GitHub tools that are blocked from the start

def connect(name, ask=getpass.getpass):
    """Add a ready-made tool server to lab.json, if it is not there, with each tool asking you. GitHub also needs
    Docker and a token of yours, asked for without showing it and kept in your data folder."""
    document = settings.load()
    if name in document["servers"]:
        return
    kept = None
    if name == "github" and not (gateway.SECRETS / "github.env").exists():
        subprocess.run(["docker", "pull", GITHUB_IMAGE], check=True)
        token = ask("GitHub token (fine-grained, only the repositories you need; not shown): ").strip()
        if not token:
            raise ValueError("No token given: GitHub was not added.")
        kept = write_secret("github", f"GITHUB_PERSONAL_ACCESS_TOKEN={token}")
    server = GITHUB_SERVER if name == "github" else {"command": ["python3", "-I", "-m", f"dr_tako.servers.{name}"]}
    server = {**server, "opt_in": True}  # only for sandboxes that name it: adding it must not widen the others
    try:
        tools = server_tool_names(name, server)
        if not tools:
            raise ValueError(f"The {name} server offers no tool.")
        modes = {tool: "deny" if name == "github" and re.search(NEVER_BY_TOOL, tool) else "approval"
                 for tool in tools}
        for note in change_server(name, server, modes, settings.revision(document)):
            print(note)
        print(f'Only sandboxes whose "servers" setting names {name} get it.')
    except BaseException:
        if kept:
            kept.unlink()  # a token that did not work is asked for again
        raise

# --- commented examples -----------------------------------------------------

EXAMPLES = paths.PACKAGE / "examples"

# The order they are listed in, group by group. "project-" ones go in a project's file; the others are lab.json's.
EXAMPLE_ORDER = (
    "project-research", "project-python", "project-rust", "project-private-data",
    "project-offline", "project-pip", "project-npm", "project-github", "project-provider-hosts",
    "project-reference", "project-review", "project-data", "project-clone",
    "project-claude-account", "project-openai", "project-ollama", "project-gateway",
    "project-resources", "project-image", "project-port",
    "project-per-agent",
    "lab-approvals", "lab-mcp-program", "lab-mcp-url", "lab-dashboard", "lab",
)
PLACEHOLDER = "/Users/you/code/project"  # stands for the project in the examples

# The guide has its own examples. It is installed inside the package; in a source folder it is in docs/.
GUIDES = {"guide-examples": "Guide: examples", "guide-all": "Guide: all of it"}

def guide_text(name):
    path = next((p for p in (paths.PACKAGE / "docs" / "GUIDE.md", paths.SOURCE / "docs" / "GUIDE.md") if p.is_file()),
                None)
    if not path:
        return "The guide is not installed here. It is docs/GUIDE.md in the lab's source folder."
    text = path.read_text(encoding="utf-8")
    if name == "guide-examples" and "\n## Examples\n" in text:
        return "## Examples\n" + text.split("\n## Examples\n", 1)[1].split("\n## ", 1)[0]
    return text

def strip_comments(text):
    """Examples have comments on their own lines only, so URLs are never touched."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))

def example(name):
    """One example file: the `// key: value` lines at its top describe it, the rest is its body."""
    lines = (EXAMPLES / f"{name}.jsonc").read_text(encoding="utf-8").splitlines()
    start = next(index for index, line in enumerate(lines) if not line.startswith("//"))
    about, key = {}, ""
    for line in lines[:start]:
        if line.startswith("//   "):
            about[key] += " " + line[5:]
        else:
            key, _, value = line[3:].partition(": ")
            about[key] = value
    return {**about, "name": name, "addable": name.startswith("project-"), "body": "\n".join(lines[start:])}

def examples():
    return [example(name) for name in EXAMPLE_ORDER]

def combine(current, added):
    """Lists are put together; an empty one empties. Anything else is replaced."""
    if not isinstance(added, list) or not added or current is None:  # None, for servers, is "all": a list narrows it
        return copy.deepcopy(added)
    path = lambda entry: entry.rsplit(":", 1)[0] if isinstance(entry, str) else entry
    if all(isinstance(e, str) and e.startswith(("/", "~")) for e in added):  # folders: one entry a path, and a clone first
        kept = [e for e in current if path(e) not in {path(a) for a in added}]
        return sorted([*kept, *added], key=lambda e: not e.endswith(":clone"))
    return [*current, *(a for a in added if a not in current)]

def add_example(name, text, folder, lab_document):
    """The project settings typed in `text`, with an example added to them.

    A list in a project file replaces lab.json's, so one that is added starts from what each agent has now: nothing
    is lost, and no agent gets an entry only another one had."""
    added = json.loads(strip_comments(example(name)["body"]).replace(PLACEHOLDER, json.dumps(folder)[1:-1]))
    document = json.loads(text)
    before = copy.deepcopy(document)
    defaults = document.setdefault("defaults", {})
    boxes = document.setdefault("sandboxes", {})

    def effective(agent, field):
        for place in (before.get("sandboxes", {}).get(agent, {}), before.get("defaults", {})):
            if field in place:
                return place[field]
        return lab_document["sandboxes"][agent][field]

    for field, value in added["defaults"].items():
        if isinstance(value, list):
            found = [json.dumps(lab_document["sandboxes"][agent][field]) for agent in settings.MODEL_AGENTS]
            common = before.get("defaults", {}).get(field, json.loads(max(found, key=found.count)))
            defaults[field] = combine(common, value)
            for agent in settings.AGENTS:
                if effective(agent, field) != common:
                    boxes.setdefault(agent, {})[field] = combine(effective(agent, field), value)
        else:
            defaults[field] = value
            for box in boxes.values():
                if field in box:
                    box[field] = value
    for agent, changes in added["sandboxes"].items():
        for field, value in changes.items():
            boxes.setdefault(agent, {})[field] = (combine(effective(agent, field), value)
                                                  if isinstance(value, list) else value)
    return json.dumps(document, indent=2)

# --- a project's settings file, edited as text ------------------------------

def check_project(folder, text):
    """The project document in `text`, validated for every agent as `run` would use it."""
    try:
        document = json.loads(text)
        if not isinstance(document, dict) or document.get("project", folder) != folder:
            raise ValueError(f'Keep "project": "{folder}".')
        return propose_project(document, [], settings.load())
    except (TypeError, AttributeError, KeyError) as error:
        raise ValueError(f"A value has the wrong type: {error}") from None

def save_project_edit(folder, original, document):
    """Save what `check_project` accepted, unless the file changed since `original` was read."""
    with session.lab_lock():
        if settings.load_project(folder) != original:
            raise ValueError("The project settings changed while you were editing. Close and open the editor again.")
        path = settings.save_project(folder, document)
    record("supervisor", "config_applied", {"changes": settings.diff(original, document), "scope": "project"})
    return path

# --- the model gateway -------------------------------------------------------

def set_gateway(gateway, expected):
    """Keep the address, model and API of the organisation's model gateway. Its key is stored by sbx, not here."""
    settings.validate_gateway(gateway)
    with session.lab_lock():
        document = settings.load()
        if settings.revision(document) != expected:
            raise ValueError("lab.json changed meanwhile. Open the window again.")
        if document["gateway"] == gateway:
            return
        before = copy.deepcopy(document)
        document["gateway"] = gateway
        settings.save(document)
    record("supervisor", "config_applied", {"changes": settings.diff(before, document)})

# --- MCP servers -------------------------------------------------------------

def parse_server(name, address):
    """A lab.json server from what was typed: a URL, or a command line."""
    text = address.strip()
    if text.startswith(("http://", "https://")):
        server = {"url": text}
    else:
        server = {"command": shlex.split(text)}
    settings.validate_servers({name: server})
    if "command" in server:
        program = settings.resolve_command(server["command"])[0]
        if not os.path.isabs(program) or not os.access(program, os.X_OK):
            raise ValueError(f"{server['command'][0]} is not an executable program.")
    return server

def write_secret(name, line):
    """secrets/<name>.env, readable by you only. Returns the file, or None if nothing was typed."""
    line = line.strip()
    if not line:
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", line):
        raise ValueError("A secret looks like KEY=value.")
    path = gateway.SECRETS / f"{name}.env"
    if path.exists():
        raise ValueError(f"{path} already exists: edit it, or leave the secret empty.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as file:
        file.write(line + "\n")
    return path

def bind_key(name):
    current = settings.load()["servers"].get(name)
    if current:
        try:
            gateway.secrets_for(name, current)
        except (ValueError, OSError):
            pass  # said when the server is used

def server_tool_names(name, server):
    """Ask a server what it offers. A command server is run on your computer to do so: confirm that first."""
    check_server_code(name, server, [*configured_folders(settings.load()), *shared_with_running()])
    bind_key(name)  # before anything new is tried under this name, the key stays with the server that has it
    pool = gateway.Pool({name: server})
    try:
        offered = pool.use(name, lambda upstream: upstream.tools())
    finally:
        pool.close()
    return [tool["name"] for tool in offered if re.fullmatch(settings.EXTERNAL_TOOL, f"{name}__{tool['name']}")]

def shared_with_running():
    """Every folder a running sandbox has, from its settings or added since."""
    found = []
    for manifest in session.sessions():
        added = [g["value"] for g in manifest.get("grants", []) if g["kind"] == "folder"]
        for record_ in manifest["resources"]:
            found += [entry.rsplit(":", 1)[0] for entry in [*record_["box"]["folders"], *added]]
    return found

def configured_folders(document):
    """Every folder lab.json or a project's settings file shares."""
    boxes = list(document["sandboxes"].values())
    for path in sorted((paths.HOME / "projects").glob("*.json")):
        try:
            project = json.loads(path.read_text(encoding="utf-8"))
            boxes += [project.get("defaults", {}), *project.get("sandboxes", {}).values()]
        except (OSError, ValueError, AttributeError):
            continue  # not a file `run` would accept either
    return [entry.rsplit(":", 1)[0] for box in boxes for entry in box.get("folders", [])]

def check_server_code(name, server, folders):
    """A server runs on your computer: its code must not be where an agent can reach it."""
    for code in settings.server_paths({name: server}):
        for folder in folders:
            if settings.inside(code, Path(folder)) or settings.inside(Path(folder), code):
                raise ValueError(f"The server's code overlaps {folder}, which an agent can see.")

def set_agent_mode(agent, tool, mode, expected):
    """What one agent may do with one tool, as its override of the shared mode. Applied to what runs. Returns notes on
    what could not be reloaded."""
    with session.lab_lock():
        document = settings.load()
        if settings.revision(document) != expected:
            raise ValueError("lab.json changed meanwhile. Open the window again.")
        policy = document["policy"]
        if tool not in policy["tools"] or mode not in settings.MODES:
            raise ValueError(f"No such tool or permission: {tool}, {mode}.")
        overrides = policy["agents"].setdefault(agent, {name: [] for name in settings.MODES})
        for names in overrides.values():
            if tool in names:
                names.remove(tool)
        if mode != policy["tools"][tool]:
            overrides[mode].append(tool)
        applied = _commit(document, expected)  # the lock is already held
        record("supervisor", "config_applied", {"agent": agent, "tool": tool, "mode": mode})
        notes, states = [line for line in applied if "could not" in line], sandboxes.states()
        for manifest in session.sessions():
            for resource in manifest["resources"]:
                if resource["agent"] == agent and states.get(resource["name"]) == "running":
                    try:
                        sandboxes.reload_tools(resource["name"])
                    except Exception as error:
                        notes.append(f"{resource['name']}: tools not reloaded ({error}); stop and start it.")
        return notes

def change_server(name, server, modes, expected):
    """Add, replace (with `modes`, {tool: mode}) or remove (server None) one server, and apply it to what runs.
    Returns notes on what could not be reloaded."""
    with session.lab_lock():
        document = settings.load()
        if settings.revision(document) != expected:
            raise ValueError("lab.json changed meanwhile. Open the window again.")
        bind_key(name)
        policy = document["policy"]
        policy["tools"] = {tool: mode for tool, mode in policy["tools"].items() if not tool.startswith(name + "__")}
        if server is None:
            document["servers"].pop(name, None)
        else:
            if document["servers"].get(name, {}).get("opt_in"):  # editing it does not give it to everyone
                server = {**server, "opt_in": True}
            check_server_code(name, server, shared_with_running())
            document["servers"][name] = server
            policy["tools"].update({f"{name}__{tool}": mode for tool, mode in modes.items()})
        for overrides in policy["agents"].values():
            for mode, names in overrides.items():
                overrides[mode] = [tool for tool in names if tool in policy["tools"]]
        applied = _commit(document, expected)  # the lock is already held
        lab.cancel_server(name)
        record("supervisor", "config_applied", {"server": name, "removed": server is None,
                                                "tools": modes or {}, "definition": server})
        notes, states = [line for line in applied if "could not" in line], sandboxes.states()
        for sandbox in sorted(session.sandbox_names(session.sessions())):
            if states.get(sandbox) == "running":
                try:
                    sandboxes.reload_tools(sandbox)
                except Exception as error:
                    notes.append(f"{sandbox}: tools not reloaded ({error}); stop and start it.")
        return notes
