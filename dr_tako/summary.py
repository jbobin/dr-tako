"""What a sandbox can reach, read from its settings once for the wizard, the full screen and the terminal."""
import hashlib
import json
from pathlib import Path
import urllib.parse

from dr_tako import skills
from dr_tako import lab
from dr_tako import settings

FILES = {"ro": "can read", "rw": "can read and CHANGE", "clone": "works on a copy of"}
TOOL_MODES = {"approval": "asks you", "allow": "runs without asking", "deny": "blocked"}

def destination(box, document):
    """Who receives your prompts and what the assistant reads, or None: nobody, the model runs on this computer."""
    if box["engine"] == "builtin":
        return "the provider of the model you pick inside, over the internet"
    if box["engine"] in settings.REMOTE_ENGINES:
        return f"{'Anthropic' if box['engine'] == 'anthropic' else 'OpenAI'}, over the internet"
    if box["engine"] == "gateway":
        address = (document["gateway"] or {}).get("url", "")
        return f"your organisation's AI gateway ({urllib.parse.urlsplit(address).hostname})"
    if settings.leaves_computer("x.model", box["model"]):
        return "Ollama's servers, over the internet"
    return None

def tools(box, agent, document):
    """(server, tool, mode) for every tool the sandbox is offered."""
    names = settings.offered(document["servers"], box.get("servers"))
    found = []
    for tool in document["policy"]["tools"]:
        server, mark, name = tool.partition("__")
        if mark and server in names:
            found.append((server, name, lab.effective_mode(document["policy"], tool, agent)))
    return found

def fingerprint(document, box, agent, project, network, ignore=()):
    """Changes when anything that decides what the sandbox can reach changes. `ignore`: servers added at Start."""
    offered = settings.offered(document["servers"], box.get("servers"))
    seen = {"agent": agent, "project": project, "box": box, "network": list(network),
            "gateway": document["gateway"] if box["engine"] == "gateway" else None,
            "servers": {name: server for name, server in offered.items() if name not in ignore},
            "tools": sorted(found for found in tools(box, agent, document) if found[0] not in ignore)}
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()

def rows(box, agent, document, grants=(), project=None, kit=(), network=None):
    """Rows (key, kind, can, what). The key says what may be done with a row: "project", "added:<number of the grant>",
    "set:<n>" (from the settings) or "tool:<name>"."""
    found = []

    def add(kind, can, what, key=None):
        found.append((key or f"set:{len(found)}", kind, can, what))

    for entry in box["folders"]:
        path, access = entry.rsplit(":", 1)
        ours = bool(project) and Path(path).resolve() == Path(project)
        add("Folder", FILES[access] + ("" if ours else " (settings)"), path, "project" if ours else None)
    for number, grant in enumerate(grants):
        if grant["kind"] == "folder":
            path, access = grant["value"].rsplit(":", 1)
            add("Folder", f"{FILES[access]} (added)", path, f"added:{number}")
    if not any(row[1] == "Folder" for row in found):
        add("Folder", "none", "none of your files", "set:none")
    if box.get("skills") and agent in skills.DESTINATIONS:
        for skill in skills.names(box["skills"]) or [f"none found in {box['skills']}"]:
            add("Skill", "given a copy of", skill)
    add("Your text", "is sent to", destination(box, document) or "nobody: the model runs on this computer")
    for site in box["egress"]:
        add("Website", "open (settings)", site)
    if box["kit_hosts"] == "keep":
        if not kit:
            add("Website", "open (settings)", "the sites built into its kit")
        for site in kit:
            add("Website", "open (kit)", site)
    for number, grant in enumerate(grants):
        if grant["kind"] != "folder":
            add("Website", "open (added)", grant["value"], f"added:{number}")
    state, hosts = network or ("verified", [])
    for host in hosts:
        add("Website", "open (sbx global rule)", host)
    if state == "unknown":
        add("Website", "unknown", "sbx's global rules could not be read")
    for port in box.get("ports", []):
        add("Port", "this computer can open", f"127.0.0.1:{port}")
    for server, name, mode in tools(box, agent, document):
        add("Tool", TOOL_MODES[mode], f"{server}: {name}", f"tool:{server}__{name}")
    return found

def text(found):
    """The rows as lines, for the terminal."""
    return "\n".join(f"  {kind:<9}  {can}: {what}" for _, kind, can, what in found)
