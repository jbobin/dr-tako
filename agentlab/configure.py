"""Change lab.json: ask an LLM for a proposal, or push hand edits to a running lab."""
import json

from agentlab import assistant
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
