#!/usr/bin/env python3
"""Policy engine, approvals, audit database and the MCP server sandboxes use: a gateway to your tool servers."""
import argparse
import contextlib
import json
import os
import secrets
import sqlite3
import sys
import termios
import threading
import time

# sbx starts `python -I -m dr_tako.lab mcp --home DIR`, without your environment: set it before paths is read.
if __name__ == "__main__" and "--home" in sys.argv[:-1]:
    os.environ["DR_TAKO_HOME"] = sys.argv[sys.argv.index("--home") + 1]
from dr_tako import __version__
from dr_tako import gateway
from dr_tako import paths
from dr_tako import settings

STATE = paths.STATE
DB = STATE / "lab.sqlite"
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MAX_PENDING = 5            # gateway approvals waiting, per sandbox
MAX_CALLS = 16             # requests of one sandbox being worked on at once
MAX_MESSAGE = 65536        # bytes of one message from the sandbox
MAX_APPROVAL_ARGS = 8000   # a supervisor must be able to read what they approve
MAX_LOGGED_ARGS = 2000
APPROVAL_WAIT = 45         # seconds a call waits for your answer before the agent gets a request id instead
CLOSING = threading.Event()  # set when sbx closes the connection: nothing approved later may run
WAITING = "('pending','approved','queued')"  # not yet sent to a server
NEW_COLUMNS = ("tool TEXT", "args TEXT", "agent TEXT", "decided REAL", "run TEXT")

def _tool(name, description, **properties):
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if properties:
        schema["required"] = list(properties)
    return {"name": name, "description": description, "inputSchema": schema}

TOOLS = [_tool("request_status", "Check a request that is still pending; an approved call runs now and its result is returned.",
               id={"type": "string"})]

@contextlib.contextmanager
def database():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(DB, os.O_CREAT | os.O_RDWR, 0o600))
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), halted INTEGER);
        INSERT OR IGNORE INTO state (id,halted) VALUES(1,0);
        CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, status TEXT, created REAL, session TEXT);
        CREATE TABLE IF NOT EXISTS policy (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, document TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time REAL, actor TEXT, action TEXT, detail TEXT);
        """)
        conn.execute("BEGIN IMMEDIATE")
        present = {row["name"] for row in conn.execute("PRAGMA table_info(requests)")}
        for column in NEW_COLUMNS:
            if column.split()[0] not in present:
                conn.execute(f"ALTER TABLE requests ADD COLUMN {column}")
        conn.execute("CREATE INDEX IF NOT EXISTS requests_status ON requests(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS requests_session ON requests(session)")
        stored = conn.execute("SELECT revision, document FROM policy WHERE id=1").fetchone()
        if not stored:
            conn.execute("INSERT INTO policy VALUES(1,1,?)", (json.dumps(settings.load()["policy"]),))
        elif json.loads(stored["document"]).get("version") != settings.POLICY_VERSION:
            # A database from an earlier format: take the policy in lab.json and drop what was waiting.
            cancel_pending(conn, "policy format changed")
            conn.execute("UPDATE policy SET revision=?,document=? WHERE id=1",
                         (stored["revision"] + 1, json.dumps(settings.load()["policy"])))
            event(conn, "supervisor", "policy_updated", {"revision": stored["revision"] + 1, "reason": "format changed"})
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def event(c, actor, action, detail):
    c.execute("INSERT INTO events(time,actor,action,detail) VALUES(?,?,?,?)",
              (time.time(), actor, action, json.dumps(detail, ensure_ascii=True)))

def runtime_event(action, detail):
    with database() as c:
        event(c, "runtime", action, detail)

def current_policy(c):
    row = c.execute("SELECT revision, document FROM policy WHERE id=1").fetchone()
    document = json.loads(row["document"])
    return row["revision"], settings.validate_policy(document)

def effective_mode(policy, tool, agent=None):
    """An agent's override, else the shared mode. Unlisted tools, and gateway tools without an agent, are denied."""
    if tool not in policy["tools"] or (agent is None and tool not in settings.BUILTIN_TOOLS):
        return "deny"
    for mode, names in policy["agents"].get(agent, {}).items():
        if tool in names:
            return mode
    return policy["tools"][tool]

def expire(c, policy):
    cutoff = time.time() - policy["approval_ttl_seconds"]
    # Unanswered requests, and approvals the agent never collected.
    query = "SELECT id FROM requests WHERE (status='pending' AND created < ?) OR (status='approved' AND decided < ?)"
    for row in c.execute(query, (cutoff, cutoff)).fetchall():
        c.execute("UPDATE requests SET status='expired' WHERE id=?", (row["id"],))
        event(c, "policy", "expired", {"id": row["id"]})

def cancel_pending(c, reason=None):
    rows = c.execute(f"SELECT id FROM requests WHERE status IN {WAITING}").fetchall()
    c.execute(f"UPDATE requests SET status='cancelled' WHERE status IN {WAITING}")
    if reason:
        for row in rows:
            event(c, "policy", "cancelled", {"id": row["id"], "reason": reason})

def cancel_server(name):
    """Cancel what waits for one server's tools: it was changed or removed. Server names have no SQL wildcards."""
    with database() as c:
        rows = c.execute(f"SELECT id FROM requests WHERE status IN {WAITING} AND tool LIKE ?", (name + "__%",))
        for row in rows.fetchall():
            c.execute("UPDATE requests SET status='cancelled' WHERE id=?", (row["id"],))
            event(c, "policy", "cancelled", {"id": row["id"], "reason": "server changed"})

def snapshot():
    with database() as c:
        revision, policy = current_policy(c)
        expire(c, policy)
        state = dict(c.execute("SELECT halted FROM state").fetchone())
        pending = [dict(row) for row in c.execute("SELECT * FROM requests WHERE status='pending' ORDER BY created")]
        for row in pending:
            row["args"] = json.loads(row["args"]) if row["args"] else None
            row["expires_at"] = row["created"] + policy["approval_ttl_seconds"]
        events = [dict(row) for row in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 50")]
        for row in events:
            row["detail"] = json.loads(row["detail"])
    return {"state": state, "policy": policy, "revision": revision, "pending": pending, "events": events}

def update_policy(document, expected_revision):
    settings.validate_policy(document)
    with database() as c:
        revision, old = current_policy(c)
        if revision != expected_revision:
            raise ValueError("Policy changed in another session. Refresh and try again.")
        if document == old:
            return revision
        expire(c, old)
        cancel_pending(c, "policy changed")
        c.execute("UPDATE policy SET revision=?,document=? WHERE id=1", (revision + 1, json.dumps(document)))
        event(c, "supervisor", "policy_updated", {"revision": revision + 1, "before": old, "after": document})
    return revision + 1

def run_of(session):
    """The id of the run that has this sandbox now. A sandbox is used again; a request belongs to one run of it."""
    for path in sorted((paths.RUN / "sessions").glob("*.json"), reverse=True):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if any(r["name"] == session for r in manifest["resources"]):
                return manifest["id"]
        except (OSError, ValueError, KeyError):
            continue
    return None

def _new_request(c, tool, args, session, agent):
    request = secrets.token_hex(8)
    c.execute("INSERT INTO requests (id,status,created,session,tool,args,agent,run) VALUES(?,?,?,?,?,?,?,?)",
              (request, "pending", time.time(), session, tool, json.dumps(args), agent, run_of(session)))
    return request

# --- gateway tools ----------------------------------------------------------

def _record(c, tool, args, session, revision, **outcome):
    """Audit a gateway call: capped arguments and result size, never result contents."""
    text = json.dumps(args)
    cut = {"arguments_cut": True, "arguments_size": len(text)} if len(text) > MAX_LOGGED_ARGS else {}
    event(c, "agent", tool, {"revision": revision, "session": session,
                             "arguments": text[:MAX_LOGGED_ARGS], **cut, **outcome})

class Refused(Exception):
    """Permission was lost while the call waited. Not the server's fault, so the pool keeps it."""

STALE = "the server changed: stop and start the session"

def _stale(pool, server):
    """Is the server this process started no longer the one in lab.json? Then today's permissions are not for it."""
    try:
        current = json.loads(settings.PATH.read_text(encoding="utf-8"))["servers"].get(server)
    except (OSError, ValueError, KeyError, AttributeError):
        return True
    return current != pool.commands.get(server)

def _stopping(session):
    for path in (paths.RUN / "sessions").glob("*.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest.get("stopping") and any(r["name"] == session for r in manifest["resources"]):
                return True
        except (OSError, ValueError, KeyError):
            continue
    return False

def _refusal(c, pool, tool, session, agent, request):
    """Why a call may not be sent now, or None."""
    _, policy = current_policy(c)
    mode = effective_mode(policy, tool, agent) if tool in policy["tools"] else "deny"
    if CLOSING.is_set() or _stopping(session):
        return "the sandbox is stopping"
    if c.execute("SELECT halted FROM state").fetchone()[0]:
        return "the lab is halted"
    if mode == "deny":
        return "denied by policy"
    if request is None and mode != "allow":
        return "the permission changed: call again"
    if request and c.execute("SELECT status FROM requests WHERE id=?", (request,)).fetchone()[0] != "queued":
        return "the call was cancelled"
    if _stale(pool, tool.split("__", 1)[0]):
        return STALE

def _run(pool, tool, args, session, agent, request=None):
    server, name = tool.split("__", 1)

    def send(upstream):
        # Inside the pool's lock and with the server started: nothing else is waited for before the call goes.
        with database() as c:
            reason = _refusal(c, pool, tool, session, agent, request)
            if request and not reason:
                c.execute("UPDATE requests SET status='running' WHERE id=?", (request,))
        if reason:
            raise Refused(reason)
        return upstream.call(name, args)

    try:
        if _stale(pool, server):  # do not even start the old one
            raise Refused(STALE)
        answer = pool.use(server, send)
    except Refused as error:
        return {"error": str(error)}, {"error": str(error), "refused": True}
    except ValueError as error:
        return {"error": str(error)}, {"error": str(error)[:300]}
    size = len(json.dumps(answer))
    failed = {"error": "the tool reported a failure"} if answer.get("isError") else {}
    return {"upstream": answer}, {"status": "applied", "result_bytes": size, **failed}

def external(tool, args, pool, session, agent):
    with database() as c:
        revision, policy = current_policy(c)
        expire(c, policy)
        known = tool in policy["tools"]
        mode = effective_mode(policy, tool, agent)
        refused = None
        if not known or mode == "deny":
            refused = "denied by policy"
        elif c.execute("SELECT halted FROM state").fetchone()[0]:
            refused = "the lab is halted"
        elif mode == "approval":
            waiting = c.execute("SELECT COUNT(*) FROM requests WHERE status='pending' AND session IS ?",
                                (session,)).fetchone()[0]
            if waiting >= MAX_PENDING:
                refused = "too many requests are waiting for approval"
            elif len(json.dumps(args)) > MAX_APPROVAL_ARGS:
                refused = "arguments are too long to be approved"
        if refused:
            _record(c, tool if known else "unknown_tool", args, session, revision, error=refused)
            return {"error": refused}
        if mode == "approval":
            request = _new_request(c, tool, args, session, agent)
            _record(c, tool, args, session, revision, status="pending", id=request)
    if mode == "approval":
        return _wait(request, pool, session, agent, policy["approval_ttl_seconds"])
    # Outside the transaction: an upstream call must not lock the database.
    result, outcome = _run(pool, tool, args, session, agent)
    outcome.pop("refused", None)
    with database() as c:
        _record(c, tool, args, session, revision, **outcome)
    return result

def _wait(request, pool, session, agent, ttl):
    """Hold the agent's call until you answer, so an approved call returns its result in one step."""
    deadline = time.monotonic() + APPROVAL_WAIT
    while time.monotonic() < deadline and not CLOSING.is_set():
        time.sleep(0.5)
        with database() as c:
            _, policy = current_policy(c)
            expire(c, policy)
            status = c.execute("SELECT status FROM requests WHERE id=?", (request,)).fetchone()[0]
        if status == "approved":
            return _collect(request, pool, session, agent)
        if status != "pending":
            return {"id": request, "status": status, "error": f"the call was {status}"}
    return {"id": request, "status": "pending", "next": "Call request_status with this id after approval.",
            "expires_in_seconds": max(0, int(ttl - APPROVAL_WAIT))}

def _collect(request, pool, session, agent):
    """An approved call runs here, exactly once, in the sandbox that asked. Otherwise, report its status."""
    with database() as c:
        revision, policy = current_policy(c)
        expire(c, policy)
        row = c.execute("SELECT * FROM requests WHERE id=? AND session IS ? AND run IS ?",
                        (request, session, run_of(session))).fetchone()
        if not row:
            return {"id": request, "status": "cancelled", "error": "the session that asked has ended"}
        if row["status"] != "approved":
            return {"id": request, "tool": row["tool"], "status": row["status"]}
        if effective_mode(policy, row["tool"], agent) == "deny" or c.execute("SELECT halted FROM state").fetchone()[0]:
            c.execute("UPDATE requests SET status='cancelled' WHERE id=?", (request,))
            return {"id": request, "tool": row["tool"], "status": "cancelled"}
        c.execute("UPDATE requests SET status='queued' WHERE id=?", (request,))  # "running" once it is sent
    tool, args = row["tool"], json.loads(row["args"])
    result, outcome = _run(pool, tool, args, session, agent, request)
    status = "cancelled" if outcome.pop("refused", False) else "failed" if "error" in outcome else "done"
    with database() as c:
        c.execute("UPDATE requests SET status=? WHERE id=?", (status, request))
        _record(c, tool, args, session, revision, id=request, **outcome)
    return result

def request_status(args, pool, session, agent):
    """Report on a request the agent stopped waiting for, and collect it if approved."""
    with database() as c:
        revision, policy = current_policy(c)
        error = None
        if effective_mode(policy, "request_status", agent) == "deny":
            error = "denied by policy"
        elif set(args) != {"id"} or not isinstance(args["id"], str):
            error = "invalid tool arguments"
        elif not c.execute("SELECT 1 FROM requests WHERE id=? AND session IS ? AND run IS ?",
                           (args["id"], session, run_of(session))).fetchone():
            error = "unknown request"
        if error:
            _record(c, "request_status", args, session, revision, error=error)
            return {"error": error}
    return _collect(args["id"], pool, session, agent)

def refuse_unknown(args, session):
    with database() as c:
        revision, _ = current_policy(c)
        _record(c, "unknown_tool", args, session, revision, error="denied by policy")
    return {"error": "denied by policy"}

def decide(request, approve):
    with database() as c:
        revision, policy = current_policy(c)
        expire(c, policy)
        state = c.execute("SELECT * FROM state").fetchone()
        row = c.execute("SELECT * FROM requests WHERE id=?", (request,)).fetchone()
        if not row or row["status"] != "pending":
            raise ValueError("Request is missing, expired or already resolved.")
        if approve and row["run"] != run_of(row["session"]):
            raise ValueError("The session that asked has ended.")
        if approve and (effective_mode(policy, row["tool"], row["agent"]) != "approval" or state["halted"]):
            raise ValueError("Action no longer satisfies policy.")
        status = "approved" if approve else "denied"  # the call itself runs when the agent collects it
        c.execute("UPDATE requests SET status=?, decided=? WHERE id=?", (status, time.time(), request))
        event(c, "supervisor", status, {"id": request, "revision": revision, "session": row["session"],
                                        "agent": row["agent"], "tool": row["tool"]})
    return status

def cancel_session(session):
    """Cancel what one sandbox is waiting for, leaving the others."""
    with database() as c:
        rows = c.execute(f"SELECT id FROM requests WHERE status IN {WAITING} AND session=?",
                         (session,)).fetchall()
        for row in rows:
            c.execute("UPDATE requests SET status='cancelled' WHERE id=?", (row["id"],))
            event(c, "policy", "cancelled", {"id": row["id"], "session": session, "reason": "session stopped"})

def running():
    """Sandbox name -> project folder (or None) of every recorded session."""
    found = {}
    for path in (paths.RUN / "sessions").glob("*.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            found.update({r["name"]: manifest.get("project") for r in manifest["resources"]})
        except (OSError, ValueError, KeyError):
            continue
    return found

def halted():
    with database() as c:
        return bool(c.execute("SELECT halted FROM state").fetchone()[0])

def halt():
    with database() as c:
        c.execute("UPDATE state SET halted=1 WHERE id=1")
        cancel_pending(c)
        event(c, "supervisor", "halt", {})

def resume():
    with database() as c:
        if c.execute("SELECT halted FROM state WHERE id=1").fetchone()[0]:
            c.execute("UPDATE state SET halted=0 WHERE id=1")
            cancel_pending(c)
            event(c, "supervisor", "resume", {})

# --- MCP over stdio ---------------------------------------------------------

class Session:
    """One sandbox's connection: who it is, and the upstream servers it has started."""
    def __init__(self, label=None, agent=None, servers=None):
        """`servers`: the only tool servers this sandbox may use; None for all but the opt-in ones."""
        self.label, self.agent = label, agent
        self.pool = gateway.Pool(settings.offered(settings.load()["servers"], servers) if agent else {})

    def tools(self):
        with database() as c:
            _, policy = current_policy(c)
        listed = list(TOOLS)
        for server in self.pool.commands:
            allowed = {name for name in policy["tools"]
                       if name.startswith(server + "__") and effective_mode(policy, name, self.agent) != "deny"}
            if not allowed:
                continue
            with database() as c:
                halted = c.execute("SELECT halted FROM state").fetchone()[0]
            # Listing starts the program on your computer: not when a call to it would be refused.
            if halted or CLOSING.is_set() or _stopping(self.label) or _stale(self.pool, server):
                continue
            try:
                offered = self.pool.use(server, lambda upstream: upstream.tools())
            except ValueError as error:
                runtime_event("server_failed", {"server": server, "session": self.label, "error": str(error)[:300]})
                continue
            listed += [{"name": f"{server}__{tool['name']}", "description": str(tool.get("description", ""))[:2000],
                        "inputSchema": tool.get("inputSchema", {"type": "object"})}
                       for tool in offered if f"{server}__{tool['name']}" in allowed]
        return listed

    def call(self, tool, args):
        """Return an MCP tool result."""
        if not isinstance(args, dict):
            result = {"error": "invalid arguments"}
        elif isinstance(tool, str) and "__" in tool and tool.partition("__")[0] not in self.pool.commands:
            result = refuse_unknown(args, self.label)
        elif isinstance(tool, str) and "__" in tool:
            result = external(tool, args, self.pool, self.label, self.agent)
        elif tool == "request_status":
            result = request_status(args, self.pool, self.label, self.agent)
        else:
            result = refuse_unknown(args, self.label)
        if "upstream" in result:
            return result["upstream"]
        return {"content": [{"type": "text", "text": json.dumps(result)}], "isError": "error" in result}

INSTRUCTIONS = ("These tools run outside the sandbox. To get data from a service they cover, call the tool "
                "instead of fetching its URL: the sandbox has no route to it. A call that needs approval waits for "
                "the user; if it returns a pending id instead, call request_status with it later.")

def rpc(message, session):
    method, params = message.get("method"), message.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("Invalid params")
    if method == "initialize":
        version = params.get("protocolVersion")
        return {"protocolVersion": version if version in PROTOCOLS else PROTOCOLS[-1], "capabilities": {"tools": {}},
                "serverInfo": {"name": "dr-tako", "version": __version__},
                "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": session.tools()}
    if method == "tools/call":
        return session.call(params.get("name"), params.get("arguments", {}))
    raise LookupError("Method not found")

def mcp(label=None, agent=None, servers=None):
    """Tool requests run in their own threads: a call may wait for approval, and sbx closes a server that
    stops answering its pings meanwhile."""
    session, output, workers = Session(label, agent, servers), threading.Lock(), []
    CLOSING.clear()

    def answer(message):
        response = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            response["result"] = rpc(message, session)
        except LookupError:
            response["error"] = {"code": -32601, "message": "Method not found"}
        except Exception:
            response["error"] = {"code": -32603, "message": "Request failed"}
        with output:
            print(json.dumps(response), flush=True)

    def lines(stream):
        while line := stream.readline(MAX_MESSAGE + 1):
            if len(line) <= MAX_MESSAGE:
                yield line
                continue
            while line and not line.endswith(b"\n"):  # skip the rest without holding it
                line = stream.readline(MAX_MESSAGE + 1)

    def refuse(message):
        reason = "too many calls are in progress: wait for one to finish"
        response = {"jsonrpc": "2.0", "id": message["id"]}
        if message["method"] == "tools/call":
            response["result"] = {"content": [{"type": "text", "text": json.dumps({"error": reason})}], "isError": True}
        else:
            response["error"] = {"code": -32000, "message": reason}
        with output:
            print(json.dumps(response), flush=True)

    try:
        for line in lines(sys.stdin.buffer):
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict) or "id" not in message:
                continue
            if message.get("method") not in ("tools/list", "tools/call"):
                answer(message)
                continue
            workers = [worker for worker in workers if worker.is_alive()]
            if len(workers) >= MAX_CALLS:
                refuse(message)
                continue
            workers.append(threading.Thread(target=answer, args=(message,)))
            workers[-1].start()
    finally:
        CLOSING.set()
        for worker in workers:
            worker.join()
        session.pool.close()

def watch(confirm=input, interval=1.0, only=None, notify=None):
    """The approvals window: show each waiting request in full and ask. Only "y" approves. `only` limits it
    to one sandbox. It ends when what it watched has stopped."""
    wanted = lambda: (only in running()) if only else bool(running())
    in_session, skipped, notified = wanted(), set(), set()
    print("APPROVALS. Requests from the agents appear here. Ctrl+C closes this view.")
    with database() as c:
        _, policy = current_policy(c)
    asking = {tool for tool, mode in policy["tools"].items() if mode == "approval"}
    asking.update(tool for modes in policy["agents"].values() for tool in modes["approval"])
    print("Waiting. Nothing to do until an agent asks. Tools that need approval: "
          + (", ".join(sorted(asking)) or "none"))
    while not in_session or wanted():
        for row in snapshot()["pending"]:
            if row["id"] in skipped or (only and row["session"] != only):
                continue
            # json.dumps escapes control characters, so arguments cannot rewrite the screen.
            folder = running().get(row["session"])
            if row["id"] not in notified:
                notified.add(row["id"])
                print("\a", end="", flush=True)  # the bell works when notifications are not allowed
                if notify:
                    notify("Approval needed", f"{row['agent'] or 'An agent'}{f' in {os.path.basename(folder)}' if folder else ''}"
                                              f" asks for {row['tool']}")
            print(f"\n{row['agent'] or 'unknown agent'}{f' in {folder}' if folder else ''} asks for {row['tool']}  (id {row['id']}, "
                  f"expires in {max(0, int(row['expires_at'] - time.time()))}s)")
            print(json.dumps(row["args"], indent=2))
            print("This call runs on your computer.")
            if sys.stdin.isatty():
                termios.tcflush(sys.stdin, termios.TCIFLUSH)  # keys typed earlier must not decide this
            answer = confirm("Approve? [y = approve, n = deny, Enter = skip] ").strip().lower()
            if answer not in ("y", "n"):
                skipped.add(row["id"])
                print("Skipped; it stays pending until it expires.")
            else:
                try:
                    print(decide(row["id"], answer == "y"))
                except ValueError as error:
                    print(error)
            print("Waiting.")
        time.sleep(interval)
    print("The session ended.")

def server_tools(name):
    """Print what a configured server offers, ready to copy into policy.tools."""
    servers = settings.load()["servers"]
    if name not in servers:
        raise ValueError(f"No server '{name}' in lab.json.")
    pool = gateway.Pool(servers)
    try:
        for tool in pool.use(name, lambda upstream: upstream.tools()):
            first = (str(tool.get("description") or "").splitlines() or [""])[0]
            print(f'"{name}__{tool["name"]}": "approval",   # {first}')
    finally:
        pool.close()

# --- command line -----------------------------------------------------------

def status():
    data = snapshot()
    state = data["state"]
    print(f"Tool calls: {'HALTED' if state['halted'] else 'ACTIVE'}")
    print(f"Policy revision: {data['revision']}")
    print("\nPending approvals")
    for row in data["pending"]:
        print(f"  {row['id']}  {row['agent'] or ''} {row['tool']} {json.dumps(row['args'])}  (expires in {max(0, int(row['expires_at'] - time.time()))}s)")
    print("\nRecent audit events")
    for row in reversed(data["events"][:15]):
        print(f"  {time.strftime('%H:%M:%S', time.localtime(row['time']))}  {row['actor']:10} {row['action']:20} {json.dumps(row['detail'])}")

def main():
    """sbx starts each sandbox's MCP server this way. Your commands are in `dr-tako` (cli.py)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["mcp"])
    parser.add_argument("--home", help="the data folder (read above)")
    parser.add_argument("--agent", choices=settings.AGENTS)
    parser.add_argument("--agent-label")
    parser.add_argument("--servers", help='the tool servers it may use, joined by "+"; without it, all')
    args = parser.parse_args()
    mcp(args.agent_label, args.agent, None if args.servers is None else [n for n in args.servers.split("+") if n])

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
