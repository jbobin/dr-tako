"""Assemble the end-of-session audit log. Chat text and in-VM shell commands are not captured."""
from collections import Counter
from datetime import datetime, timezone
import json

from dr_tako import lab
from dr_tako import paths
from dr_tako import sandboxes

def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def entry(stamp, source, **data):
    return {"time": stamp, "source": source, **data}

def private_write(path, text):
    paths.write_atomic(path, text)

# --- sources ----------------------------------------------------------------

def audit_events(manifest):
    with lab.database() as c:
        rows = c.execute("SELECT time,actor,action,detail FROM events WHERE id>? ORDER BY id",
                         (manifest["start_event_id"],)).fetchall()
    names = {r["name"] for r in manifest["resources"]}
    found = [(r, json.loads(r["detail"])) for r in rows]
    # Other sessions may run at the same time: leave out what names one of them.
    return [entry(r["time"], "audit", actor=r["actor"], action=r["action"], detail=detail) for r, detail in found
            if (not detail.get("session") or detail["session"] in names)
            and detail.get("session_id", manifest["id"]) == manifest["id"]]

def network_log(resource, now):
    # sbx keeps this per sandbox, so a reused sandbox includes earlier sessions.
    log = json.loads(sandboxes.cli("sbx", "policy", "log", resource, "--json", capture=True, timeout=30).stdout)
    if not isinstance(log, dict):
        raise ValueError("Unexpected sbx policy log format.")
    return [entry(now, "network", sandbox=resource, cumulative=True, log=log)]

def alert_history(compose, manifest, now):
    # A range selector returns stored samples only. query_range would repeat the last
    # sample of a previous stack for five minutes, reporting alerts that never fired.
    seconds = max(1, int(now - manifest["started"]))
    url = f"http://localhost:9090/api/v1/query?query=ALERTS%5B{seconds}s%5D&time={now:.0f}"
    data = json.loads(compose("exec", "-T", "prometheus", "wget", "-qO-", url).stdout)
    return [entry(float(series["values"][0][0]), "alert", labels=series["metric"],
                  last_seen=iso(float(series["values"][-1][0]))) for series in data["data"]["result"]]

def container_logs(compose, manifest, now):
    text = compose("logs", "--no-color", "--since", iso(manifest["started"])).stdout
    return [entry(now, "container", line=line) for line in text.splitlines()]

def collect(compose, manifest, now):
    """Read every source before teardown. A source that fails is reported, never skipped silently."""
    sources = [("audit events", lambda: audit_events(manifest))]
    sources += [(f"network log of {r['name']}", lambda name=r["name"]: network_log(name, now))
                for r in manifest["resources"]]
    if manifest["monitoring"]:
        sources.append(("alert history", lambda: alert_history(compose, manifest, now)))
        sources.append(("container logs", lambda: container_logs(compose, manifest, now)))
    entries, missing = [], []
    for label, read in sources:
        try:
            entries.extend(read())
        except Exception as error:
            missing.append(f"{label}: {type(error).__name__}: {error}"[:300])
    return entries, missing

# --- report -----------------------------------------------------------------

def summary(manifest, entries, missing, ended):
    of = lambda source: [e for e in entries if e["source"] == source]
    audit = of("audit")
    counts = Counter(f"{e['actor']} / {e['action']}" for e in audit)
    lines = [f"# Dr.Tako session {manifest['id']}", "",
             f"- Started: {iso(manifest['started'])}", f"- Ended: {iso(ended)}",
             "- Sandboxes: " + (", ".join(f"{r['agent']} ({r['name']})" for r in manifest["resources"]) or "none"),
             f"- Grafana: {'yes' if manifest['monitoring'] else 'no'}"]

    def section(title, rows, empty="- none"):
        lines.extend(["", f"## {title}", "", *(rows or [empty])])

    def records(*actions):
        return [f"- {iso(e['time'])} {e['actor']} {e['action']} {json.dumps(e['detail'])[:300]}"
                for e in audit if e["actor"] != "agent" and e["action"] in actions]

    access = []
    for record in manifest["resources"]:
        box = record["box"]
        overrides = {mode: names for mode, names in manifest["overrides"][record["agent"]].items() if names}
        access.append(f"- {record['agent']}: model {box['engine']} {box['model'] or '(agent default)'}; folders {box['folders'] or 'none'}; image {box.get('image') or 'default'}; "
                      f"published ports {box.get('ports') or 'none'}; egress {box['egress'] or 'none'}; "
                      f"host services {box.get('host_services') or 'none'}; "
                      f"kit hosts {box['kit_hosts']}; also blocked {box['block'] or 'none'}; "
                      f"policy overrides {overrides or 'none'}")
    if manifest["servers"]:
        access.append(f"- Gateway servers: {', '.join(manifest['servers'])}")
    section("Access granted", access)
    section("Added or removed while running", records("access_granted", "access_revoked"))
    section("Git files changed during the session", [f"- {folder}: {', '.join(json.dumps(p) for p in changed)}"
                                                    for folder, changed in manifest.get("git_changes", {}).items()])
    section("Audit events", [f"- {key}: {value}" for key, value in sorted(counts.items())])
    section("Approvals", records("applied", "approved", "denied", "expired", "cancelled"))
    section("Configuration", records("proposed", "config_applied", "policy_updated"))
    section("Alerts that fired or were pending",
            [f"- {e['labels'].get('alertname')} ({e['labels'].get('alertstate')}) {iso(e['time'])} to {e['last_seen']}"
             for e in of("alert")], "- none recorded")
    section("Network", [f"- {e['sandbox']} {verdict} {row.get('host')} x{row.get('count')}" for e in of("network")
                        for verdict in ("blocked", "allowed") for row in e["log"].get(verdict) or []],
            "- no traffic recorded")
    section("Errors", [f"- {item}" for item in manifest["errors"]])
    section("Missing sources", [f"- {item}" for item in missing])
    lines += ["", "Full records: session.jsonl. Not captured: chat text and shell commands run inside the VMs.", ""]
    return "\n".join(lines)

def write(directory, manifest, entries, missing, ended):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    ordered = sorted(entries, key=lambda item: item["time"])
    private_write(directory / "session.jsonl", "".join(json.dumps(item) + "\n" for item in ordered))
    private_write(directory / "summary.md", summary(manifest, ordered, missing, ended))
    return directory / "summary.md"
