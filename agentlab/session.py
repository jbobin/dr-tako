#!/usr/bin/env python3
"""Start and stop a whole lab session: sandboxes, Grafana and the session log."""
import argparse
import contextlib
import copy
import fcntl
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "monitoring"))
from agentlab import lab
import render
from agentlab import sandboxes
from agentlab import sessionlog
from agentlab import settings

RUN = ROOT / "run"
LOGS = ROOT / "logs"
MONITORING = ROOT / "monitoring"

# --- state files ------------------------------------------------------------

def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default

def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    sessionlog.private_write(path, json.dumps(value, indent=2) + "\n")

def active():
    return read_json(RUN / "session.json")

def save_manifest(manifest):
    write_json(RUN / "session.json", manifest)

def known_sandboxes():
    """Every sandbox the lab ever created and has not removed."""
    return read_json(RUN / "resources.json", [])

def save_known(names):
    write_json(RUN / "resources.json", names)

@contextlib.contextmanager
def netwatch_lock():
    """Held by the collector during each sample, and by stop to wait for the current one."""
    RUN.mkdir(mode=0o700, exist_ok=True)
    with open(RUN / "netwatch.lock", "a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield

def start_netwatch(session_id):
    """It ends by itself when the session record says stopping, or is gone."""
    with open(RUN / "netwatch.log", "w") as log:
        subprocess.Popen([sys.executable, "-m", "agentlab.netwatch", session_id], cwd=ROOT, env=sandboxes.environment(),
                         stdout=log, stderr=log, start_new_session=True)

# --- monitoring -------------------------------------------------------------

def monitoring_env(grafana):
    password = MONITORING / ".grafana-password"
    if not password.exists():
        sessionlog.private_write(password, secrets.token_urlsafe(24) + "\n")
    return {**sandboxes.environment(), **render.render(grafana, RUN / "monitoring"),
            "LAB_STATE_DIR": str(lab.STATE), "LAB_UID": str(os.getuid()), "LAB_GID": str(os.getgid()),
            "GRAFANA_ADMIN_PASSWORD": password.read_text().strip()}

def compose_runner(grafana):
    env = monitoring_env(grafana)
    def compose(*args, timeout=600):
        result = subprocess.run([sandboxes.executable("docker"), "compose", "-f", str(MONITORING / "compose.yaml"), *args],
                                env=env, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise ValueError(f"docker compose {args[0]} failed: {result.stderr.strip()[-400:]}")
        return result
    return compose

def monitoring_up(grafana):
    compose = compose_runner(grafana)
    compose("up", "-d")
    address = f"127.0.0.1:{grafana['port']}"
    # Never point the user at an address Grafana does not own: they would type its password there.
    if compose("port", "grafana", "3000").stdout.strip() != address:
        raise ValueError(f"Grafana is not published on {address}. Do not enter its password there.")
    compose("kill", "-s", "HUP", "prometheus")
    return address

DEFAULT_AGENT = "opencode"

# --- start ------------------------------------------------------------------

def preflight(document, agent, box):
    for name, server in document["servers"].items():
        program = settings.resolve_command(server["command"])[0]
        if not os.path.isabs(program) or not os.access(program, os.X_OK):
            raise ValueError(f"servers.{name}: {server['command'][0]} is not an executable program.")
    if document["grafana"]["enabled"]:
        sandboxes.cli("docker", "info", capture=True, timeout=60)
    sandboxes.check_sbx()
    if box["engine"] in settings.LOCAL_ENGINES:
        models = sandboxes.get_models(box["engine"])
        if box["model"] not in models and box["model"] + ":latest" not in models:
            raise ValueError(f"{agent}: model '{box['model']}' is not served at {sandboxes.ENDPOINTS[box['engine']]}.")

def last_halt():
    with lab.database() as c:
        return str(c.execute("SELECT MAX(id) FROM events WHERE actor='supervisor' AND action='halt'").fetchone()[0])

def resume_if_stop_halted():
    marker = RUN / "halted-by-stop"
    if lab.halted():
        # A halt recorded after the one made by stop is the supervisor's own and stays.
        if not marker.exists() or marker.read_text().strip() != last_halt():
            raise ValueError("The lab was halted by hand. Run `python3 -m agentlab.lab resume` first.")
        lab.resume()
    marker.unlink(missing_ok=True)

def create_sandbox(agent, box, servers, manifest):
    name = sandboxes.resource_name(agent, box)
    exists = name in sandboxes.states()
    # Recorded before creation so a failed launch can still be stopped.
    manifest["resources"].append({"agent": agent, "name": name, "box": box})
    save_manifest(manifest)
    known = known_sandboxes()
    if name not in known:
        save_known(known + [name])
    if exists:
        sandboxes.apply_blocks(name, box)
        sandboxes.reload_tools(name)
        lab.runtime_event("native_reused", {"session": name, "profile": agent})
        print(f"{agent}: reusing sandbox {name}")
        return
    sandboxes.cli("sbx", "mcp", "rm", "--force", name, check=False, capture=True)
    sandboxes.launch(agent, box, servers)
    lab.runtime_event("native_created", {"session": name, "profile": agent, **box})
    print(f"{agent}: created sandbox {name}")

def open_terminal(title, *command):
    """Run a lab script in a new Terminal window."""
    script = RUN / f"{title}.command"
    sessionlog.private_write(script, "#!/bin/zsh\ncd " + shlex.quote(str(ROOT)) + " && exec "
                             + shlex.join([sys.executable, *command]) + "\n")
    script.chmod(0o700)
    subprocess.run(["open", "-a", "Terminal", str(script)], check=True)

MODELS = ("local", *settings.REMOTE_ENGINES, "gateway")
NETWORKS = {"provider": "block", "all": "keep"}  # --network -> kit_hosts

def chosen_box(document, agent, model=None, network=None):
    """The agent's lab.json settings with this session's --model and --network applied."""
    box = copy.deepcopy(document["sandboxes"][agent])
    if model == "local" and box["engine"] not in settings.LOCAL_ENGINES:
        raise ValueError(f"--model local: set sandboxes.{agent}.engine to llamacpp or ollama in lab.json.")
    if model in settings.REMOTE_ENGINES:
        if model not in settings.DEFAULT_MODEL_ENGINES[agent]:
            raise ValueError(f"{agent} cannot use --model {model}.")
        box.update(engine=model, model=None, host_services=[])
    elif model == "gateway":
        if not document["gateway"]:
            raise ValueError('--model gateway: fill "gateway" in lab.json first.')
        box.update(engine="gateway", model=document["gateway"]["model"], host_services=[settings.MODEL_SERVICE])
    if network:
        box["kit_hosts"] = NETWORKS[network]
    settings.validate_sandbox(agent, box, document["servers"])
    return box

def start(agent=DEFAULT_AGENT, terminals=True, browser=True, model=None, network=None):
    if active():
        raise ValueError("A session is already recorded. Run ./stop.sh first.")
    document = settings.load()
    grafana = document["grafana"]
    box = chosen_box(document, agent, model, network)
    preflight(document, agent, box)
    RUN.mkdir(mode=0o700, exist_ok=True)
    resume_if_stop_halted()
    with lab.database() as c:
        start_event = c.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
        policy_revision, _ = lab.current_policy(c)
    manifest = {"id": time.strftime("%Y%m%d-%H%M%S"), "started": time.time(), "start_event_id": start_event,
                "resources": [], "monitoring": False, "grafana": grafana, "errors": [],
                "overrides": document["policy"]["agents"], "servers": sorted(document["servers"])}
    save_manifest(manifest)
    try:
        lab.update_policy(document["policy"], policy_revision)
        lab.runtime_event("lab_started", {"session_id": manifest["id"], "config_revision": settings.revision(document)})
        sandboxes.configure_host(box)
        if grafana["enabled"]:
            manifest["monitoring"] = True
            save_manifest(manifest)
            url = f"http://{monitoring_up(grafana)}/d/agentlab-supervision"
            print(f"Grafana: {url}  (user admin, password in monitoring/.grafana-password)")
            if browser:
                subprocess.run(["open", url], check=False)
        create_sandbox(agent, box, document["servers"], manifest)
        if manifest["monitoring"]:
            start_netwatch(manifest["id"])
        if terminals:
            open_terminal(f"attach-{agent}", "-m", "agentlab.session", "attach", agent)
        else:
            print(f"Attach {agent}: python3 -m agentlab.session attach {agent}")
        print("On first attach sbx asks to let a sandbox reach its model service. Review and answer it in that terminal.")
    except BaseException as error:
        manifest["errors"].append(f"start: {type(error).__name__}: {error}"[:500])
        save_manifest(manifest)
        print("Start failed; stopping what was created.", file=sys.stderr)
        stop()
        raise
    return manifest

def approvals_here():
    """Ask in the terminal that started the lab. Leaving this view does not stop anything."""
    reopen = "python3 -m agentlab.lab watch"
    if not sys.stdin.isatty():
        print(f"Approvals: {reopen}")
        return
    print("Stop the lab with ./stop.sh from another terminal.")
    try:
        lab.watch()
    except (KeyboardInterrupt, EOFError):
        print(f"\nThe lab is still running. Approvals: {reopen}   Stop: ./stop.sh")

def attach(agent):
    record = next((r for r in (active() or {}).get("resources", []) if r["agent"] == agent), None)
    if not record:
        raise ValueError(f"No running session includes {agent}.")
    if lab.halted():
        raise ValueError("Lab halted.")
    lab.runtime_event("native_attached", {"session": record["name"], "profile": agent, **record["box"]})
    try:
        sandboxes.attach(agent, record["box"])
    finally:
        lab.runtime_event("native_detached", {"session": record["name"], "profile": agent})

# --- stop -------------------------------------------------------------------

def remove_sandboxes(errors):
    remaining = []
    for name in known_sandboxes():
        result = sandboxes.cli("sbx", "rm", "--force", name, check=False, capture=True, timeout=120)
        sandboxes.cli("sbx", "mcp", "rm", "--force", name, check=False, capture=True, timeout=60)
        if result.returncode and "not found" not in result.stderr.lower():
            errors.append(f"remove {name}: {result.stderr.strip()[-200:]}")
            remaining.append(name)
    save_known(remaining)

def stop(remove=False):
    manifest = active()
    if not manifest:
        if remove and known_sandboxes():
            errors = []
            remove_sandboxes(errors)
            print("\n".join(errors) or "Removed the lab's sandboxes.")
        else:
            print("No session is running.")
        return None
    errors = manifest["errors"]

    def step(label, action):
        try:
            return action()
        except Exception as error:
            errors.append(f"{label}: {type(error).__name__}: {error}"[:500])
            return None

    def halt():
        if not lab.halted():
            lab.halt()
            sessionlog.private_write(RUN / "halted-by-stop", last_halt() + "\n")
    step("halt tool calls", halt)

    def end_netwatch():
        manifest["stopping"] = True
        save_manifest(manifest)
        with netwatch_lock():  # wait for a sample in progress; no new one can start
            (lab.STATE / "network.json").unlink(missing_ok=True)
    step("stop network collector", end_netwatch)
    for record in manifest["resources"]:
        step(f"stop {record['name']}", lambda: sandboxes.cli(
            "sbx", "stop", record["name"], check=False, capture=True, timeout=180))
    still_running = []
    if manifest["resources"]:
        states = step("list sandboxes", sandboxes.states)
        still_running = [r["name"] for r in manifest["resources"]
                         if states is None or states.get(r["name"]) not in (None, "stopped", "created", "exited")]
        errors.extend(f"sandbox not confirmed stopped: {name}" for name in still_running)
    step("record stop", lambda: lab.runtime_event("lab_stopped", {"session_id": manifest["id"]}))
    compose = None
    if manifest["monitoring"]:
        compose = step("prepare Grafana", lambda: compose_runner(manifest["grafana"]))
    # Read every log source before anything is torn down.
    entries, missing = sessionlog.collect(compose, manifest, time.time())
    grafana_down = True
    if manifest["monitoring"]:
        grafana_down = compose is not None and step("stop Grafana", lambda: compose("down")) is not None
    if remove and not still_running:
        step("remove sandboxes", lambda: remove_sandboxes(errors))
    for script in RUN.glob("*.command"):
        script.unlink()
    report = sessionlog.write(LOGS / manifest["id"], manifest, entries, missing, time.time())
    if still_running or not grafana_down:
        save_manifest(manifest)
        print(f"Stop is incomplete; run ./stop.sh again. Log so far: {report}", file=sys.stderr)
    else:
        (RUN / "session.json").unlink(missing_ok=True)
        print(f"Stopped. Session log: {report}")
    for item in errors + missing:
        print(f"  note: {item}", file=sys.stderr)
    return report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["start", "stop", "attach"])
    parser.add_argument("name", nargs="?", choices=settings.AGENTS, help=f"Agent (start defaults to {DEFAULT_AGENT})")
    parser.add_argument("--model", choices=MODELS, help="Where the model runs (start only; default: lab.json)")
    parser.add_argument("--network", choices=list(NETWORKS), help="Only what the model needs, or all the kit's hosts")
    parser.add_argument("--no-terminals", action="store_true", help="Do not open the agent window")
    parser.add_argument("--no-browser", action="store_true", help="Do not open Grafana")
    parser.add_argument("--remove", action="store_true", help="Also delete the lab's sandboxes and the work inside them")
    args = parser.parse_args()
    if args.command == "start":
        start(args.name or DEFAULT_AGENT, terminals=not args.no_terminals, browser=not args.no_browser,
              model=args.model, network=args.network)
        approvals_here()
    elif args.command == "stop":
        stop(remove=args.remove)
    elif not args.name:
        parser.error("attach needs an agent name.")
    else:
        attach(args.name)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
