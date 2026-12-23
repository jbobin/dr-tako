"""Record what the session's sandbox can reach and what goes in and out, for Grafana.

One collector runs on the host per session and writes state/network/<sandbox>.json, which the exporter reads."""
import ipaddress
import json
import os
from pathlib import Path
import sys
import time

from agentlab import lab
from agentlab import sandboxes
from agentlab import session

INTERVAL = 5
IGNORED = ("lo", "docker", "veth", "br-")
LISTEN = "0A"

def output(name):
    return lab.STATE / "network" / f"{name}.json"

def label(agent, project, name):
    """How Grafana names this sandbox."""
    return f"{agent}: {Path(project).name if project else 'no folder'} ({name[-4:]})"

def sbx_json(*args):
    return json.loads(sandboxes.cli("sbx", *args, "--json", capture=True, timeout=30).stdout)

def destinations(name):
    log = sbx_json("policy", "log", name)
    return [{"host": str(row.get("host")), "verdict": verdict, "count": int(row.get("count", 0)),
             "last_seen": str(row.get("last_seen", ""))}
            for verdict in ("allowed", "blocked") for row in log.get(verdict) or []]

def rules(name):
    """What is effectively open: allowed destinations that no deny rule overrides."""
    found = {"allow": set(), "deny": set()}
    for rule in sandboxes.network_rules_of(name):
        if rule.get("status", "active") == "active" and rule.get("decision") in found:
            found[rule["decision"]].update(rule.get("resources", []))
    denied = found["deny"] - {"**"}  # "**" is the default for whatever nothing allows
    return sorted(r for r in found["allow"] if not any(sandboxes.covers(pattern, r) for pattern in denied))

def ports(name):
    return [{key: str(item.get(key, "")) for key in ("host_ip", "host_port", "sandbox_port", "protocol")}
            for item in sbx_json("port", "ls", name) or []]

def declared(published, allowed):
    """Mark the ports lab.json asked for: on 127.0.0.1, with the same number inside. Others are not expected."""
    return [{**port, "declared": port["host_ip"] == "127.0.0.1" and port["host_port"] == port["sandbox_port"]
             and port["host_port"].isdigit() and int(port["host_port"]) in allowed} for port in published]

def address(text):
    """The kernel writes addresses as hex, byte-swapped in 32-bit words."""
    raw = bytes.fromhex(text)
    return str(ipaddress.ip_address(b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))))

def parse_proc(text):
    """Bytes through the VM's own interfaces and listening TCP ports, from /proc/net/{dev,tcp,tcp6}."""
    received = sent = 0
    listening = set()
    for line in text.splitlines():
        name, colon, numbers = line.partition(":")
        fields = numbers.split()
        if colon and len(fields) == 16 and fields[0].isdigit():  # a /proc/net/dev row
            if not name.strip().startswith(IGNORED):
                received, sent = received + int(fields[0]), sent + int(fields[8])
            continue
        fields = line.split()
        if len(fields) > 3 and fields[0].endswith(":") and fields[3] == LISTEN:
            host, port = fields[1].split(":")
            listening.add((address(host), int(port, 16)))
    return {"in": received, "out": sent}, [{"address": a, "port": p} for a, p in sorted(listening)]

def inside(name):
    # `sbx exec` starts a stopped sandbox, so the caller checks that it is running.
    text = sandboxes.cli("sbx", "exec", name, "cat", "/proc/net/dev", "/proc/net/tcp", "/proc/net/tcp6",
                         capture=True, timeout=30).stdout
    return parse_proc(text[:200_000])

def sample(record, project=None, grants=()):
    name = record["name"]
    data = {"time": time.time(), "sandbox": name, "agent": record["agent"], "failed": [],
            "where": label(record["agent"], project, name),
            "folders": [dict(zip(("path", "access"), entry.rsplit(":", 1))) for entry in
                        [*record["box"]["folders"], *(g["value"] for g in grants if g["kind"] == "folder")]]}

    def read(source, action, default):
        try:
            return action()
        except Exception:
            data["failed"].append(source)
            return default

    data["destinations"] = read("policy log", lambda: destinations(name), [])
    data["rules"] = read("policy rules", lambda: rules(name), [])
    data["ports"] = read("published ports", lambda: declared(ports(name), record["box"].get("ports", [])), [])
    data["running"] = read("sandbox state", lambda: sandboxes.states().get(name) == "running", False)
    data["bytes"], data["listening"] = None, []
    if data["running"]:
        data["bytes"], data["listening"] = read("inside the sandbox", lambda: inside(name), (None, []))
    return data

def write(data):
    path = output(data["sandbox"])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(data, file)
    temporary.replace(path)

def step(session_id):
    """One sample. False once the session is over or being stopped."""
    # Holding the lock means `stop` cannot stop the sandbox between our state check and `sbx exec`.
    with session.netwatch_lock(session_id):
        manifest = session.find(session_id)
        if not manifest or manifest.get("stopping"):
            return False
        if manifest["resources"]:
            write(sample(manifest["resources"][0], manifest.get("project"), manifest.get("grants", ())))
    return True

def main():
    while step(sys.argv[1]):
        time.sleep(INTERVAL)

if __name__ == "__main__":
    main()
