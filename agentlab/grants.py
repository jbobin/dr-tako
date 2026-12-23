"""Folders and websites added to a running sandbox, checked and applied with sbx. They are not part of the sandbox's
settings, so its name stays. sbx keeps them across stops: the session must take them back when it stops."""
from pathlib import Path

from agentlab import sandboxes
from agentlab import settings

KINDS = ("folder", "host")
MAX_FOLDERS = 8

def check(kind, value, record, granted, servers):
    """The value as it will be applied, or ValueError saying why it may not be added to this sandbox."""
    box, name = record["box"], record["name"]
    added = [g["value"] for g in granted if g["kind"] == kind]
    if kind == "folder":
        path, access = settings.shared_folder(value, servers)
        if access == "clone":
            raise ValueError("A clone is made when a sandbox is created: add the folder read only or read and write.")
        shared = [entry.rsplit(":", 1)[0] for entry in [*box["folders"], *added]]
        for other in shared:
            if settings.inside(Path(path), Path(other)) or settings.inside(Path(other), Path(path)):
                raise ValueError(f"{path} overlaps {other}, which this sandbox already has.")
        if len(shared) >= MAX_FOLDERS:
            raise ValueError(f"A sandbox has at most {MAX_FOLDERS} folders.")
        return f"{path}:{access}"
    if kind != "host":
        raise ValueError("Add a folder or a host.")
    rule, = settings.egress_rules([value])
    settings.egress_rules([*box["egress"], *added, rule])  # the limit on their number
    rules = sandboxes.network_rules_of(name)
    open_already = {host.lower() for r in rules if r["decision"] == "allow" for host in r["resources"]}
    if rule in added or rule in open_already:
        raise ValueError(f"{rule} is already open to this sandbox.")
    denied = [host for r in rules if r["decision"] == "deny" for host in r["resources"] if host != "**"]
    for pattern in [*denied, *settings.block_rules(box["block"])]:
        if sandboxes.covers(pattern.lower(), rule):
            raise ValueError(f"{rule} stays blocked: the sandbox denies {pattern}, and a deny rule wins.")
    return rule

def add(name, kind, value):
    if kind == "folder":
        path, access = value.rsplit(":", 1)
        sandboxes.cli("sbx", "--no-input", "mount", name, f"{path}:{path}:{access}", capture=True, timeout=180)
    else:
        sandboxes.cli("sbx", "policy", "allow", "network", "--sandbox", name, value, capture=True, timeout=60)

def remove(name, kind, value):
    """Take it back. It is not an error that it is already gone."""
    if name not in sandboxes.states():
        return  # deleted, and its mounts and rules with it
    if kind == "folder":
        path = value.rsplit(":", 1)[0]
        done = sandboxes.cli("sbx", "--no-input", "umount", name, path, capture=True, check=False, timeout=180)
        if done.returncode and "nothing to unmount" not in done.stderr:
            raise ValueError(f"sbx could not unmount {path}: {done.stderr.strip()[-200:]}")
        return
    done = sandboxes.cli("sbx", "policy", "rm", "network", "--sandbox", name, "--resource", value, "--force",
                         capture=True, check=False, timeout=60)
    # Confirmed by looking: an error for a rule that is not there is fine, a rule that remains is not.
    if any(r["decision"] == "allow" and r.get("scope") == f"sandbox:{name}" and value in r["resources"]
           for r in sandboxes.network_rules_of(name)):
        raise ValueError(f"sbx did not remove the rule for {value}: {done.stderr.strip()[-200:]}")
