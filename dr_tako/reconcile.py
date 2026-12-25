"""Before a sandbox is used again, compare what it has with what the settings give it. sbx keeps what was added to
a sandbox, by hand or by something that went wrong. Less access than the settings is left as it is."""
import json
import os
import shlex
import subprocess

from dr_tako import sandboxes
from dr_tako import settings

def _json(*args):
    return json.loads(sandboxes.cli("sbx", *args, "--json", capture=True, timeout=60).stdout)

def _folders(name, box, servers, found):
    entries, clone = sandboxes.mounts(name, box, servers)
    wanted = {}  # path -> writable
    for index, entry in enumerate(entries):
        path = os.path.realpath(entry.removesuffix(":ro"))
        writable = not entry.endswith(":ro") and not (clone and index == 0)  # a clone's source is read only
        wanted[path] = writable or wanted.get(path, False)
    runtime = {m["host_path"] for m in found.get("runtime_mounts") or []}
    for mount in found["host_mounts"]:
        path = os.path.realpath(mount["host_path"])
        if path in wanted and (wanted[path] or mount["read_only"]):
            continue
        what = f"can write {path}" if path in wanted else f"has the folder {path}"
        yield what, (f"sbx umount {name} {shlex.quote(mount['host_path'])}"
                     if mount["host_path"] in runtime else None)

def _ports(name, box, found):
    for port in found:
        if not (port["host_ip"] == "127.0.0.1" and port["host_port"] == port["sandbox_port"]
                and port["host_port"] in box["ports"]):
            where = f"{port['host_ip']}:{port['host_port']}:{port['sandbox_port']}"
            yield f"publishes port {where}", f"sbx port unpublish {name} {where}"

def _network(name, box, rules):
    expected = {*settings.egress_rules(box["egress"]), *box["host_services"]}
    if box["engine"] in settings.REMOTE_ENGINES:
        expected.update(sandboxes.CLOUD_DOMAINS[box["engine"]].split(","))
    denied = [settings.canonical(host) for rule in rules if rule["decision"] == "deny"
              for host in rule["resources"] if host != "**"]  # sbx's own "everything else"
    for rule in rules:
        # The kit's own rules are what "kit_hosts" decides, and `apply_blocks` has seen to them.
        if rule["decision"] != "allow" or rule.get("scope") != f"sandbox:{name}" or rule["name"].startswith("kit:"):
            continue
        for resource in rule["resources"]:
            try:
                host = settings.canonical(resource)
            except ValueError:
                host = resource
            covered = any(host == d or (":" in host and sandboxes.covers(d, host)) for d in denied)
            if host not in expected and not covered:
                yield (f"may reach {resource}", f"sbx policy rm network --sandbox {name} "
                                                f"--resource {shlex.quote(resource)} --force")

def extra_access(name, box, servers):
    """(what, command that removes it or None) for everything the sandbox has beyond `box`."""
    try:
        return [*_folders(name, box, servers, _json("inspect", name)),
                *_ports(name, box, _json("port", "ls", name) or []),
                *_network(name, box, sandboxes.network_rules_of(name))]
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"Cannot check what {name} has access to, so it is not used: {error}") from None

def check(name, box, servers):
    extras = extra_access(name, box, servers)
    if not extras:
        return
    lines = "".join(f"\n  - it {what}" + (f"\n      remove it: {command}" if command else "")
                    for what, command in extras)
    raise ValueError(f"{name} has more access than your settings give, so it is not used:{lines}\n"
                     f"Or delete it, which loses the work inside: dr-tako sandboxes rm {name}")

def global_allows():
    """Network rules made outside the lab that open a destination to every sandbox."""
    rules = _json("policy", "ls")["rules"]
    return sorted({resource for rule in rules
                   if rule.get("resource_type") == "network" and rule.get("decision") == "allow"
                   and str(rule.get("scope", "")).startswith("global") for resource in rule["resources"]})

def network_state():
    """("verified", []): only the sandbox's own rules decide. ("broader", hosts): global rules open these too.
    ("unknown", []): the rules could not be read."""
    try:
        found = global_allows()
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return "unknown", []
    return ("broader", found) if found else ("verified", [])

def global_warning():
    state, found = network_state()
    if state == "unknown":
        return "sbx's global network rules could not be read (`sbx policy ls`): what else is open is unknown."
    if found:
        return (f"sbx has global rules that open {', '.join(found[:8])}{' and more' if len(found) > 8 else ''} to "
                "every sandbox, the lab's included (see `sbx policy ls`).")
