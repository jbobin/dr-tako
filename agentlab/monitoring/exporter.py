"""Read-only Prometheus exporter for Agent Lab's host-side SQLite audit database."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import time

TOOLS = ("request_status", "unknown_tool")
RESULTS = ("read", "pending", "applied", "denied_or_error")
SESSION_EVENTS = {"native_attached": "started", "native_detached": "detached"}
DECISIONS = ("applied", "denied", "cancelled", "expired")
UNAVAILABLE = (b"# HELP agentlab_database_available Whether the audit database was readable.\n"
               b"# TYPE agentlab_database_available gauge\nagentlab_database_available 0\n")

MAX_HOSTS, MAX_ITEMS, MAX_LABEL = 50, 100, 120

def timestamp(text):
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return 0

def network(database, metric):
    """What the collectors wrote, one file per sandbox. Names come from the sandbox, so their number and length
    are limited."""
    families = {}  # name -> (kind, help, values): each metric is declared once, whatever the number of sandboxes

    def add(name, kind, help_text, values):
        families.setdefault(name, (kind, help_text, []))[2].extend(values)

    for path in sorted((Path(database).parent / "network").glob("*.json"))[:MAX_ITEMS]:
        try:
            sandbox_metrics(json.loads(path.read_text(encoding="utf-8")), add)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for name, (kind, help_text, values) in families.items():
        metric(name, kind, help_text, values)

def sandbox_metrics(data, add):
    label = lambda value: str(value)[:MAX_LABEL]
    who = {"sandbox": label(data["sandbox"]), "agent": label(data["agent"]), "where": label(data["where"])}
    rows_of = lambda pairs: [({**who, **labels}, value) for labels, value in pairs]
    one = lambda name, kind, help_text, pairs: add(name, kind, help_text, rows_of(pairs))
    one("network_sample_timestamp_seconds", "gauge", "When the sandbox was last observed.", [({}, data["time"])])
    one("sandbox_running", "gauge", "One while a session's sandbox is running.", [({}, int(data["running"]))])
    one("network_source_failed", "gauge", "Sources that could not be read in the last observation.",
        [({"source": source}, 1) for source in data["failed"]])
    counts, seen = Counter(), {}
    for verdict in ("allowed", "blocked"):
        rows = sorted((r for r in data["destinations"] if r["verdict"] == verdict), key=lambda r: -r["count"])
        for index, row in enumerate(rows):
            host = label(row["host"]) if index < MAX_HOSTS else "other"
            counts[host, verdict] += row["count"]
            seen[host, verdict] = max(seen.get((host, verdict), 0), timestamp(row["last_seen"]))
    one("network_requests", "gauge", "Requests per destination since the sandbox was created.",
        [({"host": h, "verdict": v}, n) for (h, v), n in sorted(counts.items())])
    one("network_last_seen_seconds", "gauge", "Unix time of the last request per destination.",
        [({"host": h, "verdict": v}, t) for (h, v), t in sorted(seen.items())])
    if data["bytes"]:
        one("sandbox_bytes_total", "counter", "Bytes through the VM's interface, as reported inside it.",
            [({"direction": d}, data["bytes"][d]) for d in ("in", "out")])
    one("sandbox_listening_port", "gauge", "TCP ports listening inside the sandbox.",
        [({"address": label(p["address"]), "port": p["port"]}, 1) for p in data["listening"][:MAX_ITEMS]])
    one("published_port", "gauge", "Ports published from the host into the sandbox.",
        [({**{key: label(p[key]) for key in ("host_ip", "host_port", "sandbox_port", "protocol")},
           "declared": str(bool(p.get("declared"))).lower()}, 1)
         for p in data["ports"][:MAX_ITEMS]])
    one("allow_rule", "gauge", "Destinations the sandbox is allowed to contact.",
        [({"resource": label(r)}, 1) for r in data["rules"][:MAX_ITEMS]])
    one("shared_folder", "gauge", "Host folders shared with the sandbox.",
        [({"path": label(f["path"]), "access": f["access"]}, 1) for f in data["folders"][:MAX_ITEMS]])

def escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')

def read(database):
    """One consistent, read-only snapshot."""
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        halted = c.execute("SELECT halted FROM state WHERE id=1").fetchone()[0]
        revision, document = c.execute("SELECT revision,document FROM policy WHERE id=1").fetchone()
        requests = c.execute("SELECT created,status FROM requests").fetchall()
        events = c.execute("SELECT time,actor,action,detail FROM events ORDER BY id").fetchall()
    return halted, revision, json.loads(document)["approval_ttl_seconds"], requests, events

def collect(database, now=None):
    now = time.time() if now is None else now
    halted, revision, ttl, requests, events = read(database)
    tools, sessions, decisions, open_sessions = Counter(), Counter(), Counter(), set()
    for _, actor, action, raw in events:
        detail = json.loads(raw)
        if actor == "agent" and (action in TOOLS or "__" in action):  # older history may hold other names
            tool = action  # lab.py records only listed tools, else "unknown_tool"
            result = "denied_or_error" if "error" in detail else detail.get("status") if "__" in tool else "read"
            tools[tool, result if result in RESULTS else "read"] += 1
        elif actor == "runtime" and action in SESSION_EVENTS:
            outcome, session = SESSION_EVENTS[action], detail.get("session")
            sessions[outcome] += 1
            if session:
                (open_sessions.add if outcome == "started" else open_sessions.discard)(session)
        elif actor == "supervisor" and action in ("applied", "approved", "denied"):
            decisions["denied" if action == "denied" else "applied"] += 1
    pending = [created for created, status in requests if status == "pending" and created + ttl >= now]
    # Request rows reflect cancellations and expirations once they are persisted.
    decisions["cancelled"] = sum(status == "cancelled" for _, status in requests)
    decisions["expired"] = sum(status == "expired" or (status == "pending" and created + ttl < now)
                               for created, status in requests)

    out = []
    def metric(name, kind, help_text, values):
        out.extend([f"# HELP agentlab_{name} {help_text}", f"# TYPE agentlab_{name} {kind}"])
        for labels, value in values:
            suffix = ",".join(f'{key}="{escape(label)}"' for key, label in labels.items())
            out.append(f"agentlab_{name}{'{' + suffix + '}' if suffix else ''} {value}")

    def gauge(name, help_text, value):
        metric(name, "gauge", help_text, [({}, value)])

    gauge("database_available", "Whether the Agent Lab audit database was read successfully.", 1)
    gauge("halted", "One while tool calls are halted.", halted)
    gauge("policy_revision", "Active authorization policy revision.", revision)
    gauge("pending_approvals", "Unexpired pending approval requests.", len(pending))
    gauge("oldest_pending_seconds", "Age of oldest unexpired pending approval, zero if none.",
          round(max((now - created for created in pending), default=0), 3))
    gauge("approval_ttl_seconds", "Configured approval expiration duration.", ttl)
    metric("mcp_calls_total", "counter", "Recorded MCP calls, grouped by tool and result.",
           [({"tool": t, "result": r}, tools[t, r]) for t in sorted({*TOOLS, *(t for t, _ in tools)}) for r in RESULTS])
    metric("session_events_total", "counter", "Recorded agent session lifecycle events.",
           [({"outcome": outcome}, sessions[outcome]) for outcome in SESSION_EVENTS.values()])
    gauge("unclosed_sessions", "Recorded sessions without a detach event; not direct VM health.", len(open_sessions))
    metric("approval_outcomes", "gauge", "Recorded and derived approval outcome totals.",
           [({"decision": decision}, decisions[decision]) for decision in DECISIONS])
    gauge("last_event_timestamp_seconds", "Unix time of most recent stored audit event.",
          max((row[0] for row in events), default=0))
    network(database, metric)
    return "\n".join(out) + "\n"

def serve(database, host, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/metrics":
                self.send_error(404)
                return
            try:
                payload = collect(database).encode()
            except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
                payload = UNAVAILABLE
            # Always 200: Prometheus discards the body of an error response.
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer((host, port), Handler) as server:
        server.serve_forever()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9108)
    args = parser.parse_args()
    serve(args.database, args.listen, args.port)
