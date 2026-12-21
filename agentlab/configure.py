"""Change lab.json: ask an LLM for a proposal, or push hand edits to a running lab."""
import copy
import json

from agentlab import assistant
from agentlab import sandboxes
from agentlab import lab
from agentlab import session
from agentlab import settings

def apply_live(document):
    """Apply what can change while running: permissions now, Grafana if it is up."""
    with lab.database() as c:
        policy_revision, _ = lab.current_policy(c)
    lab.update_policy(document["policy"], policy_revision)
    watched, grafana = [m for m in session.sessions() if m["monitoring"]], document["grafana"]
    if watched and grafana["enabled"] and any(grafana != m["grafana"] for m in watched):
        session.monitoring_up(grafana)
        for manifest in watched:
            session.save_manifest({**manifest, "grafana": grafana})
        return ["Permissions and Grafana applied."]
    return ["Permissions applied."]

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

def ask(request, backend, confirm=input):
    """Show the assistant's proposal and save it only on an explicit yes."""
    current = settings.load()
    result = assistant.propose(request, current, backend)
    record("assistant", "proposed", {"backend": backend, "request": request, "changes": result["changes"]})
    if not result["changes"]:
        print("The assistant proposed no change.")
        return False
    for change in result["changes"]:
        mark = "ACCESS " if change["sensitive"] else "       "
        print(f"  {mark}{change['path']}: {json.dumps(change['old'])} -> {json.dumps(change['new'])}")
    if confirm("Apply these changes? [y/N] ").strip().lower() != "y":
        print("Nothing saved.")
        return False
    if settings.revision(settings.load()) != settings.revision(current):
        raise ValueError("lab.json changed while you were deciding. Ask again.")
    settings.save(result["config"])
    record("supervisor", "config_applied", {"changes": result["changes"]})
    for line in apply_live(result["config"]):
        print("Saved. " + line)
    if any(change["path"].startswith("sandboxes.") for change in result["changes"]):
        print("Sandbox changes take effect at the next start.")
    return True

# --- the interview ----------------------------------------------------------

PROJECT_PATHS = tuple([f"defaults.{field}" for field in settings.SANDBOX_FIELDS] +
                      [f"sandboxes.{agent}.{field}" for agent in settings.AGENTS for field in settings.SANDBOX_FIELDS])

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
            print(f"         {c['path']}: {json.dumps(c['old'])} -> {json.dumps(c['new'])}")
        if confirm("Apply these changes? [y/N] ").strip().lower() == "y":
            chosen += ordinary
    for c in (c for c in changes if c["sensitive"]):
        print(f"  ACCESS {c['path']}: {json.dumps(c['old'])} -> {json.dumps(c['new'])}")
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
        if settings.load_project(project) != current:
            raise ValueError("The project settings changed while you were deciding. Run it again.")
        print(f"Saved {settings.save_project(project, result)}. It applies to a new sandbox at the next `agentlab run` here.")
    else:
        settings.validate(result)
        if settings.revision(settings.load()) != settings.revision(current):
            raise ValueError("lab.json changed while you were deciding. Run it again.")
        settings.save(result)
        for line in apply_live(result):
            print("Saved. " + line)
        if any(c["path"].startswith("sandboxes.") for c in chosen):
            print("Sandbox changes take effect at the next start, in a new sandbox.")
    record("supervisor", "config_applied", {"changes": chosen, "scope": "project" if project else "lab"})
    return True
