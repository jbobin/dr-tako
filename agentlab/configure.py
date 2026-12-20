#!/usr/bin/env python3
"""Change lab.json: ask an LLM for a proposal, or push hand edits to a running lab."""
import argparse
import json
import subprocess
import sys

from agentlab import assistant
from agentlab import lab
from agentlab import session
from agentlab import settings

def apply_live(document):
    """Apply what can change while running: permissions now, Grafana if it is up."""
    with lab.database() as c:
        policy_revision, _ = lab.current_policy(c)
    lab.update_policy(document["policy"], policy_revision)
    manifest, grafana = session.active(), document["grafana"]
    if manifest and manifest["monitoring"] and grafana["enabled"] and grafana != manifest["grafana"]:
        session.monitoring_up(grafana)
        session.save_manifest({**session.active(), "grafana": grafana})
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

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    proposal = commands.add_parser("ask", help="Describe a change in plain language")
    proposal.add_argument("request")
    proposal.add_argument("--claude", action="store_true",
                          help="Use Claude (sends the request, settings and host facts to Anthropic)")
    commands.add_parser("apply", help="Push your hand edits of lab.json to the running lab")
    args = parser.parse_args()
    if args.command == "ask":
        ask(args.request, "claude" if args.claude else "local")
    else:
        apply()

if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nNothing saved.", file=sys.stderr)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
