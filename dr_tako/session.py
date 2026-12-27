"""Start and stop a whole lab session: sandboxes, Grafana and the session log."""
import contextlib
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import time

from dr_tako import desktop
from dr_tako import gitguard
from dr_tako import grants
from dr_tako import images
from dr_tako import lab
from dr_tako import paths
from dr_tako import reconcile
from dr_tako.monitoring import render
from dr_tako import sandboxes
from dr_tako import sessionlog
from dr_tako import settings
from dr_tako import skills as skill_copies
from dr_tako import summary

RUN = paths.RUN
LOGS = paths.LOGS

# --- state files ------------------------------------------------------------

def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default

def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    sessionlog.private_write(path, json.dumps(value, indent=2) + "\n")

def record_path(session_id):
    return RUN / "sessions" / f"{session_id}.json"

def sessions():
    """The sessions that are running, or were not fully stopped, oldest first."""
    earlier = read_json(RUN / "session.json")  # recorded when only one session was possible
    if earlier:
        save_manifest(earlier)
        (RUN / "session.json").unlink()
    return [read_json(path) for path in sorted((RUN / "sessions").glob("*.json"))]

def find(session_id):
    return read_json(record_path(session_id))

def save_manifest(manifest):
    write_json(record_path(manifest["id"]), manifest)

def sandbox_names(manifests):
    return {r["name"] for manifest in manifests for r in manifest["resources"]}

def interrupted(manifest):
    """Left half created: it says so, and no command is at work."""
    if manifest.get("state") != "creating":
        return False
    RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(RUN / "lab.lock", "a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
    return True

def describe(manifest):
    agents = ", ".join(r["agent"] for r in manifest["resources"]) or "starting"
    return f"{agents} in {manifest['project']}" if manifest.get("project") else f"{agents}, no folder"

def show_sessions():
    found = sessions()
    print("Sessions" if found else "No session is running.")
    for manifest in found:
        print(f"  {describe(manifest)}  ({', '.join(sorted(sandbox_names([manifest]))) or manifest['id']})"
              + ("  interrupted: `dr-tako stop` cleans it up" if interrupted(manifest) else ""))

def known_sandboxes():
    """Every sandbox the lab ever created and has not removed."""
    return read_json(RUN / "resources.json", [])

def save_known(names):
    write_json(RUN / "resources.json", names)

def origins():
    """What each known sandbox was made for: agent, project folder and flags."""
    return read_json(RUN / "origins.json", {})

def current(name, origin):
    """Would the settings of today still use this sandbox?"""
    try:
        box = chosen_box(settings.load(), origin["agent"], origin["model"], origin["network"],
                         origin["project"], origin.get("asked", origin["share"]))
    except (KeyError, OSError, ValueError):
        return False
    return sandboxes.resource_name(origin["agent"], box) == name

def command_for(origin):
    words = ["dr-tako run", origin["agent"], f"--model {origin['model']}" if origin["model"] else "",
             f"--network {origin['network']}" if origin["network"] else "",
             {"rw": "--rw", "ro": "--ro", "clone": "--clone"}.get(origin.get("asked", origin["share"]), ""),
             "--no-folder" if not origin["share"] else "",
             f"--skills {shlex.quote(origin['skills'])}" if origin.get("skills") else ""]
    return " ".join(word for word in words if word) + (f" in {origin['project']}" if origin["project"] else "")

@contextlib.contextmanager
def locked(name):
    RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(RUN / f"{name}.lock", "a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if name == "lab":
                print("Waiting for another dr-tako command to finish...", file=sys.stderr, flush=True)
            fcntl.flock(file, fcntl.LOCK_EX)
        yield

def netwatch_lock(session_id):
    """Held by a collector during each sample, and by stop to wait for the current one."""
    return locked(f"netwatch-{session_id}")

def lab_lock():
    """One start or stop at a time."""
    return locked("lab")

def start_netwatch(session_id):
    """It ends by itself when the session record says stopping, or is gone."""
    with open(RUN / "netwatch.log", "a") as log:
        subprocess.Popen([sys.executable, "-m", "dr_tako.netwatch", session_id], cwd=paths.SOURCE, env=sandboxes.environment(),
                         stdout=log, stderr=log, start_new_session=True)

# --- monitoring -------------------------------------------------------------

def monitoring_env(grafana):
    password = paths.HOME / "grafana-password"
    if not password.exists():
        sessionlog.private_write(password, secrets.token_urlsafe(24) + "\n")
    render.stage(RUN / "monitoring")
    return {**sandboxes.environment(), **render.render(grafana, RUN / "monitoring"),
            "LAB_STATE_DIR": str(lab.STATE), "LAB_UID": str(os.getuid()), "LAB_GID": str(os.getgid()),
            "GRAFANA_ADMIN_PASSWORD": password.read_text().strip()}

def run_compose(target, env):
    """`docker compose` on the lab's stack, which `target` names by its file or its project name."""
    def compose(*args, timeout=600):
        result = subprocess.run([sandboxes.executable("docker"), "compose", *target, *args],
                                env=env, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise ValueError(f"docker compose {args[0]} failed: {result.stderr.strip()[-400:]}")
        return result
    return compose

def project_name():
    """Grafana's containers and volumes: one set per data folder. The usual folder keeps the name it always had."""
    name = "dr-tako-observability"
    if paths.HOME.resolve() == (Path.home() / ".dr-tako").resolve():
        return name
    return f"{name}-{hashlib.sha256(str(paths.HOME).encode()).hexdigest()[:8]}"

def compose_runner(grafana):
    env = monitoring_env(grafana)
    return run_compose(["-p", project_name(), "-f", str(RUN / "monitoring" / "compose.yaml")], env)

def compose_by_name():
    """Enough to read and stop containers that exist, when the stack's files cannot be prepared."""
    return run_compose(["-p", project_name()], sandboxes.environment())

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
        if "command" not in server:
            continue
        program = settings.resolve_command(server["command"])[0]
        if not os.path.isabs(program) or not os.access(program, os.X_OK):
            raise ValueError(f"servers.{name}: {server['command'][0]} is not an executable program.")
    sandboxes.check_sbx()
    if box["engine"] in settings.LOCAL_ENGINES:
        models = sandboxes.get_models(box["engine"])
        if box["model"] not in models and box["model"] + ":latest" not in models:
            raise ValueError(f"{agent}: model '{box['model']}' is not served at {sandboxes.ENDPOINTS[box['engine']]}. "
                             "Start it, or run `dr-tako setup`.")

def docker_problem():
    """Why Grafana cannot run, or None."""
    try:
        done = sandboxes.cli("docker", "info", capture=True, check=False, timeout=60)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return str(error)
    return "Docker is not running" if done.returncode else None

def last_halt():
    with lab.database() as c:
        return str(c.execute("SELECT MAX(id) FROM events WHERE actor='supervisor' AND action='halt'").fetchone()[0])

def resume_if_stop_halted():
    marker = RUN / "halted-by-stop"
    if lab.halted():
        # A halt recorded after the one made by stop is the supervisor's own and stays.
        if not marker.exists() or marker.read_text().strip() != last_halt():
            raise ValueError("The lab was halted by hand. Run `dr-tako resume` first.")
        lab.resume()
    marker.unlink(missing_ok=True)

def record_kit(manifest):
    """Note the sites a kit left open, so they can be listed by name."""
    record = manifest["resources"][0]
    if record["box"]["kit_hosts"] == "keep":
        try:
            record["kit"] = sandboxes.kit_allowed(record["name"])
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
            return  # the summary then says "the sites built into its kit"
        save_manifest(manifest)

def forget_records(name):
    """What was noted about a sandbox's content. The same settings give the same name again, and none of this is true
    of the new one: `git apply` would offer the old one's commit."""
    for kind in ("reviewed", "loaded"):
        (RUN / kind / f"{name}.json").unlink(missing_ok=True)

def note_git_files(manifest, entries):
    """Before an agent can write in these folders: the state of the files Git acts on."""
    noted = manifest.setdefault("git_files", {})
    for folder in gitguard.shared(entries):
        noted.setdefault(folder, gitguard.look(folder))

def report_git_files(manifest):
    """Once the sandbox is stopped: what changed among them, by the agent or by you."""
    from dr_tako.gitflow import safe, without_password  # gitflow needs this module
    found = {}
    for folder, before in manifest.get("git_files", {}).items():
        changed, added = gitguard.changes(folder, before)
        if changed:
            found[folder] = changed
            print(f"{gitguard.NOTICE} in {folder} during the session. Git may run what they name: read them before "
                  "you use Git there.")
            for path in changed[:20]:
                print(f"  {safe(path, '')}")
            for line in added[:20]:
                print(f"    new in its configuration: {without_password(line)[:200]}")
    manifest["git_changes"] = found
    if found:
        lab.runtime_event("git_files_changed", {"session_id": manifest["id"], "folders": found})

def create_sandbox(agent, box, servers, manifest, origin):
    """Make the sandbox, or reuse it. Returns whether it was made."""
    stale = sandboxes.refresh_policy()  # a reused sandbox mounts its folders again too
    try:
        return _create_sandbox(agent, box, servers, manifest, origin)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        if not stale:
            raise
        raise ValueError(f"{error} Before that, sbx could not refresh its policy: {stale}. If the computer has just "
                         "woken up, wait a minute and try again; otherwise run `sbx login`.") from error

def _create_sandbox(agent, box, servers, manifest, origin):
    name = sandboxes.resource_name(agent, box)
    exists = name in sandboxes.states()
    # Recorded before creation so a failed launch can still be stopped.
    manifest["resources"].append({"agent": agent, "name": name, "box": box})
    save_manifest(manifest)
    known = known_sandboxes()
    if name not in known:
        save_known(known + [name])
    before = origins()
    # A sandbox not marked ready was interrupted while being set up, so it was never attached: nothing is in it.
    ready = exists and before.get(name, {}).get("ready", True)
    # What is really shared as a clone, wherever it was asked for: deleting the sandbox must fetch from it first.
    first = (box["folders"] or [""])[0]
    origin = {**origin, "clone": first.rsplit(":", 1)[0] if first.endswith(":clone") else None,
              "custom": bool(box["image"]), "ready": ready}
    # Where the agent starts is settled when the sandbox is made. Those made before this was recorded had the lab's
    # empty folder only when every share was read only.
    if ready:
        only_ro = bool(box["folders"]) and all(entry.endswith(":ro") for entry in box["folders"])
        origin["scratch"] = before.get(name, {}).get("scratch", only_ro)
    else:
        origin["scratch"] = sandboxes.starts_in_scratch(box)
    write_json(RUN / "origins.json", {**before, name: origin})
    if exists and not ready:
        print(f"Setting up {name} was not finished last time: making it again.")
        sandboxes.cli("sbx", "rm", "--force", name, capture=True, timeout=120)
        exists = False
    if not exists:
        for other, was in before.items():
            if (other != name and other in known and (was["agent"], was["project"]) == (agent, origin["project"])
                    and not current(other, was)):
                print(f"Settings changed: {other} was made for this agent here and is not reused; work inside it "
                      f"is not carried over. Delete it with `dr-tako sandboxes rm {other}`.")
    if exists:
        sandboxes.apply_blocks(name, box, agent)  # only takes away
        reconcile.check(name, box, servers)
        sandboxes.reload_tools(name)
        lab.runtime_event("native_reused", {"session": name, "profile": agent})
        print(f"{agent}: reusing sandbox {name}")
        return False
    forget_records(name)
    sandboxes.cli("sbx", "mcp", "rm", "--force", name, check=False, capture=True)
    sandboxes.launch(agent, box, servers)
    write_json(RUN / "origins.json", {**origins(), name: {**origin, "ready": True}})
    lab.runtime_event("native_created", {"session": name, "profile": agent, **box})
    print(f"{agent}: created sandbox {name}")
    return True

def link_shared(manifest):
    """Refresh what an agent that starts in the lab's empty folder finds there. Returns the link names."""
    record = manifest["resources"][0]
    if not origins().get(record["name"], {}).get("scratch"):
        return []
    added = [g["value"] for g in manifest.get("grants", []) if g["kind"] == "folder"]
    try:
        return sandboxes.signpost(record["name"], record["box"], settings.load()["servers"], added)
    except (OSError, ValueError) as error:  # a convenience: the folders are mounted either way
        print(f"Could not link the shared folders where {record['agent']} starts: {error}", file=sys.stderr)
        return []

def open_terminal(title, *command):
    """Run a lab script in a new terminal window. False if none can be opened."""
    script = RUN / f"{title}.command"
    sessionlog.private_write(script, "#!/bin/sh\ncd " + shlex.quote(str(paths.SOURCE))
                             + " && DR_TAKO_HOME=" + shlex.quote(str(paths.HOME)) + " exec "
                             + shlex.join([sys.executable, *command]) + "\n")
    script.chmod(0o700)
    return desktop.open_terminal(script)

MODELS = ("local", *settings.REMOTE_ENGINES, "gateway", "own")
NETWORKS = {"provider": "block", "all": "keep"}  # --network -> kit_hosts

def chosen_box(document, agent, model=None, network=None, project=None, share=None, extra=None):
    """The agent's lab.json settings, then the project's, then this session's flags. `share` ("rw", "ro" or "clone")
    adds the project folder, first so the agent starts in it. "default": a clone or read only if the settings
    list this folder that way, else read and write."""
    box = copy.deepcopy(document["sandboxes"][agent])
    if project:
        box.update(settings.project_overrides(project, agent))
    box.update(extra or {})  # settings not saved yet, for a preview
    if model and agent in settings.OWN_ACCOUNT_AGENTS:
        raise ValueError(f"{agent} uses its own account: --model does not apply.")
    if model == "own" and agent not in settings.OWN_MODEL_AGENTS:
        raise ValueError(f"{agent} cannot use --model own: only {', '.join(settings.OWN_MODEL_AGENTS)} brings models.")
    if model == "local" and box["engine"] not in settings.LOCAL_ENGINES:
        raise ValueError(f"--model local: set sandboxes.{agent}.engine to llamacpp or ollama in lab.json.")
    if model not in (None, "local", "own") and box["engine"] == "builtin" and agent in settings.OWN_MODEL_AGENTS:
        box["kit_hosts"] = "block"  # what its own models needed open is not needed by another
    if model == "own":
        if network == "provider":
            raise ValueError("--network provider would close everything --model own needs. Leave it out, or list the "
                             "hosts in egress and set kit_hosts to block.")
        box.update(engine="builtin", model=None, host_services=[], kit_hosts="keep")
    elif model in settings.REMOTE_ENGINES:
        if model not in settings.MODEL_AGENTS[agent]:
            raise ValueError(f"{agent} cannot use --model {model}.")
        box.update(engine=model, model=None, host_services=[])
    elif model == "gateway":
        if not document["gateway"]:
            raise ValueError(f'--model gateway: fill "gateway" ("url", "wire", "model") in {settings.PATH} first, or '
                             'choose the gateway in `dr-tako`. See "Models and accounts" in the guide.')
        box.update(engine="gateway", model=document["gateway"]["model"], host_services=[settings.MODEL_SERVICE])
    if network:
        box["kit_hosts"] = NETWORKS[network]
    settings.validate_sandbox(agent, box, document["servers"])
    if project and share:
        ours = lambda entry: Path(entry.rsplit(":", 1)[0]).resolve() == Path(project)
        if share == "default":
            listed = {entry.rsplit(":", 1)[1] for entry in box["folders"] if ours(entry)}
            share = next((access for access in ("clone", "ro") if access in listed), "rw")  # the most careful
        try:
            settings.shared_folder(f"{project}:{share}", document["servers"])
        except ValueError as error:
            raise ValueError(f"Cannot share the current folder. {error} Run from a project folder, or add "
                             "--no-folder.") from None
        others = [entry for entry in box["folders"] if not ours(entry)]
        box["folders"] = [f"{project}:{share}", *others]
        settings.validate_sandbox(agent, box, document["servers"])
    return box

def start(agent=DEFAULT_AGENT, terminals=True, browser=True, model=None, network=None, project=None, share=None,
          monitoring=True, extra=None, expect=None, skills=None):
    """`extra`: settings confirmed but not saved yet. `expect`: the fingerprint of what was confirmed. `skills`: a
    folder of skills for this run, instead of the setting."""
    if skills:
        if agent not in skill_copies.DESTINATIONS:
            raise ValueError(f"--skills works with {', '.join(skill_copies.DESTINATIONS)}, not {agent}.")
        extra = {**(extra or {}), "skills": skills}
    with lab_lock():
        return _start(agent, terminals, browser, model, network, project, share, monitoring, extra, expect, skills)

def _start(agent, terminals, browser, model, network, project, share, monitoring, extra, expect, skills):
    document = settings.load()
    if not monitoring:  # this session only: lab.json is not changed
        document = {**document, "grafana": {**document["grafana"], "enabled": False}}
    grafana = document["grafana"]
    project = str(Path(project).resolve()) if project else None
    box = chosen_box(document, agent, model, network, project, share, extra)
    # What was asked for, and what it came to: the second is what is shared, and what `stop` acts on.
    asked, share = share, box["folders"][0].rsplit(":", 1)[1] if project and share else share
    name, running = sandboxes.resource_name(agent, box), sessions()
    # The lock is held here, so a session still "creating" is one that was interrupted.
    if any(other.get("state") == "creating" and name in sandbox_names([other]) for other in running):
        raise ValueError("Starting this session was interrupted. Run `dr-tako stop` to clean it up, then run again.")
    if any(other.get("stopping") for other in running):
        raise ValueError("A stop did not finish. Run `dr-tako stop --all` first.")
    if name in sandbox_names(running):
        raise ValueError(f"{agent} is already running here. Open it with `dr-tako attach {agent}`, or `dr-tako stop`.")
    preflight(document, agent, box)
    wanted, notes = {}, []  # read before anything is started, so a bad folder stops here
    if box["skills"] and agent in skill_copies.DESTINATIONS:
        wanted, notes = skill_copies.read(box["skills"], agent)
    elif box["skills"]:
        notes = [f"Skills are not copied for {agent}."]
    reachable = reconcile.network_state()
    if expect and summary.fingerprint(document, box, agent, project, reachable) != expect:
        raise ValueError("Settings changed since you confirmed them: nothing was started. Read them again.")
    if reachable[0] == "unknown" and box["kit_hosts"] == "block":
        raise ValueError("sbx's network rules could not be read (`sbx policy ls`), so what this sandbox could reach "
                         "is unknown: nothing was started.")
    warning = reconcile.global_warning()
    if warning:
        print(f"Warning: {warning}")
    problem = docker_problem() if grafana["enabled"] else None
    if problem:  # the dashboard is optional: approvals and the log do not need it
        print(f"Warning: starting without Grafana: {problem}")
        grafana = {**grafana, "enabled": False}
    RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
    resume_if_stop_halted()
    with lab.database() as c:
        start_event = c.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
        policy_revision, _ = lab.current_policy(c)
    manifest = {"id": time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2), "started": time.time(), "start_event_id": start_event,
                "resources": [], "monitoring": False, "grafana": grafana, "errors": [],
                "overrides": document["policy"]["agents"], "servers": sorted(document["servers"]), "project": project, "network": list(reachable),
                "state": "creating"}
    note_git_files(manifest, box["folders"])
    save_manifest(manifest)
    try:
        lab.update_policy(document["policy"], policy_revision)
        lab.runtime_event("lab_started", {"session_id": manifest["id"], "config_revision": settings.revision(document)})
        sandboxes.configure_host(box)
        if grafana["enabled"]:
            shown = any(other["monitoring"] for other in running)  # Grafana is shared, and already open
            manifest["monitoring"] = True
            save_manifest(manifest)
            url = f"http://{monitoring_up(grafana)}/d/dr-tako-supervision"
            print(f"Grafana: {url}  (no login to view; to edit: user admin, password in "
                  f"{paths.HOME / 'grafana-password'})")
            if browser and not shown:
                desktop.open_browser(url)
        if project and share:
            how = {"rw": "read and write", "ro": "read only", "clone": "as a private clone"}[share]
            print(f"Sharing {project} ({how}) with {agent}.")
            if asked == "default" and share != "rw":
                print("  As the settings ask. To share the folder itself, read and write: --rw.")
            if share == "clone":
                print("  The folder itself is read only for the agent. Its commits are fetched into your repository "
                      "when you run `dr-tako stop`, under refs/sandboxes/; nothing is merged for you.")
            if share == "rw":
                print("  Treat what it changes there as untrusted: review it before you run any of it, "
                      "including hooks and scripts.")
        if project and settings.project_file(project).exists():
            print(f"Project settings: {settings.project_file(project)}")
        created = create_sandbox(agent, box, document["servers"], manifest,
                                 {"agent": agent, "project": project, "share": share if project else None,
                                  "asked": asked if project else None,
                                  "model": model, "network": network, "skills": skills})
        record_kit(manifest)
        if agent in skill_copies.DESTINATIONS:
            copied, more = skill_copies.load(name, agent, wanted, created)
            if copied:
                print(f"Skills copied from {box['skills']}: {', '.join(copied)}")
            notes += more
        for note in notes:
            print(note)
        print("What it can reach:")
        record = manifest["resources"][0]
        print(summary.text(summary.rows(record["box"], agent, document, project=project, kit=record.get("kit", ()),
                                        network=reachable)))
        links = link_shared(manifest)
        if links:
            print(f"  {agent} starts in an empty folder. What you shared is linked there: "
                  + ", ".join(f"{link}/" for link in links))
        if manifest["monitoring"]:
            start_netwatch(manifest["id"])
        if not (terminals and open_terminal(f"attach-{name}", "-m", "dr_tako.cli", "attach", agent,
                                             "--session", manifest["id"])):
            print(f"Attach {agent}: dr-tako attach {agent}")
        manifest["state"] = "running"
        save_manifest(manifest)
        if box["host_services"]:
            print("On first attach sbx asks to let a sandbox reach its model service. Review and answer it in that terminal.")
    except BaseException as error:
        manifest["errors"].append(f"start: {type(error).__name__}: {error}"[:500])
        save_manifest(manifest)
        print("Start failed; stopping what was created.", file=sys.stderr)
        _stop(manifest)
        raise
    return manifest

# --- access added while running ---------------------------------------------

def session_for(session_id, folder):
    """The session meant: by id, else the only one, else the only one of this folder."""
    running = sessions()
    found = [m for m in running if (m["id"] == session_id if session_id else
                                    len(running) == 1 or m.get("project") == folder)]
    if (len(found) != 1 or not found[0]["resources"] or found[0].get("stopping")
            or found[0].get("state") == "creating"):
        raise ValueError("No single running session is meant. Run this from its project's folder, or name it with "
                         "--session.")
    return found[0]

def keep_for_project(project, record, kind, value):
    """Write it to the project's settings, so later starts in this folder have it."""
    field = "folders" if kind == "folder" else "egress"
    document = settings.load()
    agent = record["agent"]
    box = {**document["sandboxes"][agent], **settings.project_overrides(project, agent)}
    if value not in box[field]:
        box[field] = [*box[field], value]
    settings.validate_sandbox(agent, box, document["servers"])
    saved = settings.load_project(project)
    saved.setdefault("sandboxes", {}).setdefault(agent, {})[field] = box[field]
    return settings.save_project(project, saved)

def grant(kind, value, session_id=None, folder=None, keep=False):
    """Add a folder or a website to a running sandbox, until its session stops."""
    with lab_lock():
        manifest = session_for(session_id, folder)
        record, project = manifest["resources"][0], manifest.get("project")
        if kind == "folder" and sandboxes.states().get(record["name"]) != "running":
            raise ValueError(f"A folder can only be added to a running sandbox. Open the agent first "
                             f"(`dr-tako attach {record['agent']}`), then add it.")
        if keep and not project:
            raise ValueError("This session has no project folder to keep it for.")
        granted = manifest.setdefault("grants", [])
        value = grants.check(kind, value, record, granted, settings.load()["servers"])
        entry = {"kind": kind, "value": value}
        # Recorded first: whatever happens next, stop knows what to take back.
        granted.append(entry)
        if kind == "folder":
            note_git_files(manifest, [value])
        save_manifest(manifest)
        try:
            grants.add(record["name"], kind, value)
        except Exception:
            grants.remove(record["name"], kind, value)
            granted.remove(entry)
            save_manifest(manifest)
            raise
        lab.runtime_event("access_granted", {"session": record["name"], **entry})
        print(f"Added {value} to {record['name']} until the session stops.")
        if kind == "folder":
            link_shared(manifest)
        if keep:
            path = keep_for_project(project, record, kind, value)
            print(f"Also saved in {path}: the next start here makes a new sandbox with it. Work inside this one is "
                  "not carried over.")

def take_back(manifest, entry):
    name = manifest["resources"][0]["name"]
    grants.remove(name, entry["kind"], entry["value"])
    manifest["grants"].remove(entry)
    save_manifest(manifest)
    lab.runtime_event("access_revoked", {"session": name, **entry})
    if entry["kind"] == "folder":
        link_shared(manifest)

def revoke(kind, value, session_id=None, folder=None):
    with lab_lock():
        manifest = session_for(session_id, folder)
        entry = next((g for g in manifest.get("grants", [])
                      if g["kind"] == kind and value in (g["value"], g["value"].rsplit(":", 1)[0])), None)
        if not entry:
            raise ValueError(f"{value} was not added to this session.")
        take_back(manifest, entry)
        print(f"Removed {entry['value']}.")

def approvals_here(manifest, notify=True):
    """Ask, for this session's sandbox, in the terminal that started it. Leaving this view does not stop anything."""
    reopen = "dr-tako approve"
    if not sys.stdin.isatty():
        print(f"Approvals: {reopen}")
        return
    print("Stop the lab with `dr-tako stop` from another terminal.")
    try:
        lab.watch(only=next(iter(sandbox_names([manifest])), None), notify=desktop.notify if notify else None)
    except (KeyboardInterrupt, EOFError):
        print(f"\nThe lab is still running. Approvals: {reopen}   Stop: dr-tako stop")

def attach(agent, session_id=None, folder=None):
    """Open the running agent: of the given session, else of the only one, else of the one in this folder."""
    with lab_lock():  # not while a start or a stop is changing things
        found = [(manifest, r) for manifest in sessions() for r in manifest["resources"]
                 if r["agent"] == agent and session_id in (None, manifest["id"])]
        if len(found) > 1:
            found = [(manifest, r) for manifest, r in found if manifest.get("project") == folder]
            if len(found) != 1:
                raise ValueError(f"Several {agent} sessions are running. Run this from the project's folder.")
        if not found:
            raise ValueError(f"No running session includes {agent}.")
        manifest, record = found[0]
        if manifest.get("stopping") or manifest.get("state") == "stopping":
            raise ValueError("This session is stopping. Run `dr-tako stop` to finish, then `dr-tako run`.")
        if manifest.get("state") == "creating":  # the lock is free, so nothing is creating it any more
            raise ValueError("Starting this session was interrupted. Run `dr-tako stop`, then `dr-tako run`.")
    if lab.halted():
        raise ValueError("Lab halted.")
    lab.runtime_event("native_attached", {"session": record["name"], "profile": agent, **record["box"]})
    try:
        sandboxes.attach(agent, record["box"])
    finally:
        lab.runtime_event("native_detached", {"session": record["name"], "profile": agent})

# --- sandboxes --------------------------------------------------------------

def sandbox_rows():
    """Each sandbox of the lab: its name, agent, state, and the settings that use it."""
    known = known_sandboxes()
    if not known:
        return []
    listing, made = sandboxes.listing(), origins()
    rows = []
    for name in known:
        item, origin = listing.get(name), made.get(name)
        if origin and current(name, origin):
            use = f"used by `{command_for(origin)}`"
        else:
            use = "older settings" + (f", was in {origin['project']}" if origin and origin["project"] else "")
        agent = item.get("agent", "?") if item else "?"
        rows.append({"name": name, "agent": agent, "image": image_of(name, origin, agent) if item else "",
                     "state": item.get("status", item.get("state", "?")) if item else "gone", "use": use})
    return rows

def image_of(name, origin, agent):
    """Is the sandbox's image the one new sandboxes of its agent get?"""
    if (origin or {}).get("custom"):
        return "custom"
    agent = (origin or {}).get("agent", agent)
    kit, pin = sandboxes.kit_reference(name, agent), images.reference(agent)
    return ("current" if kit == pin else "older") if kit and pin else "?"

def list_sandboxes():
    rows = sandbox_rows()
    if not rows:
        print("The lab has no sandboxes.")
    for row in rows:
        print(f"{row['name']}  {row['agent']:10} {row['state']:10} {row['image']:8} {row['use']}")

def unused_sandboxes():
    """The lab's sandboxes that no session runs and no settings use any more: {name: origin or None}."""
    made, busy = origins(), sandbox_names(sessions())
    return {name: made.get(name) for name in known_sandboxes()
            if name not in busy and not (made.get(name) and current(name, made[name]))}

def clone_of(name, origin):
    """The repository a sandbox has a private clone of, or None."""
    if not origin:
        return None
    if "clone" in origin:
        return origin["clone"]
    # Recorded by an earlier version: the flag, else the settings, if they still give this sandbox.
    if origin.get("share") == "clone" and origin.get("project"):
        return origin["project"]
    try:
        box = chosen_box(settings.load(), origin["agent"], origin["model"], origin["network"],
                         origin["project"], origin.get("asked", origin["share"]))
    except (KeyError, OSError, ValueError):
        return None
    first = (box["folders"] or [""])[0]
    same = sandboxes.resource_name(origin["agent"], box) == name
    return first.rsplit(":", 1)[0] if same and first.endswith(":clone") else None

def unsaved_work(name, repository):
    """What deleting this clone's sandbox would lose besides what a fetch brings, or None. Files that Git ignores
    and other worktrees are not looked at."""
    def git(*args, check=True):
        return sandboxes.cli("sbx", "exec", name, "git", "-C", repository, *args, capture=True, check=check,
                             timeout=120)
    try:
        if name not in sandboxes.states():
            return None
        sandboxes.cli("sbx", "exec", name, "true", capture=True, timeout=120)  # starting it prints: not git's answer
        found = []
        changed = git("status", "--porcelain=v1", "--untracked-files=normal").stdout.splitlines()
        if changed:
            found.append(f"{len(changed)} changed or new file(s)")
        if git("stash", "list").stdout.strip():
            found.append("stashed changes")
        if (git("rev-parse", "-q", "--verify", "HEAD", check=False).returncode == 0
                and not git("for-each-ref", "--count=1", "--contains", "HEAD",
                            "refs/heads", "refs/remotes").stdout.strip()):
            found.append("commits on no branch")
    except Exception as error:
        print(f"Could not look for unsaved work in {name}: {error}", file=sys.stderr)
        return "work that could not be checked"
    return ", ".join(found) or None

def kept_message(name, reason):
    if reason is None:
        return (f"kept {name}: its clone's commits could not be fetched. To discard them: "
                f"sbx rm --force {name}, then `dr-tako sandboxes rm {name}`")
    return (f"kept {name}: its clone has {reason}. To keep it, run the agent there again and commit; "
            f"to delete it anyway: dr-tako sandboxes rm --discard {name}")

def keep_unfetched_clones(names, discard=False):
    """Fetch the commits of clones about to be deleted, and look for work a fetch would not bring unless `discard`.
    Returns (names safe to delete, the message for each one kept)."""
    made, safe, kept = origins(), [], []
    for name in names:
        repository = clone_of(name, made.get(name))
        if repository:
            record = {"name": name, "box": {"folders": [f"{repository}:clone"]}}
            failed = fetch_clones({"resources": [record]})
            reason = None if failed or discard else unsaved_work(name, repository)
            if failed or reason:
                sandboxes.cli("sbx", "stop", name, check=False, capture=True, timeout=180)  # looking started it
                kept.append(kept_message(name, reason))
                continue
        safe.append(name)
    return safe, kept

def confirmed(question, yes):
    if yes:
        return True
    if not sys.stdin.isatty():
        raise ValueError("This needs your answer in a terminal; add --yes to go ahead without asking.")
    return input(f"{question} [y/N] ").strip().lower() == "y"

def prune(yes=False):
    """Delete the sandboxes that nothing uses any more, after fetching the commits of clones."""
    old = unused_sandboxes()
    if not old:
        print("Nothing to prune: every sandbox is in use or current.")
        return
    states = sandboxes.states()
    for name, origin in old.items():
        print(f"{name}  {states.get(name, 'gone'):10} " + (f"{origin['agent']} in {origin['project']}" if origin else "no record"))
    if not confirmed(f"Delete {len(old)} sandbox(es) and the work inside them?", yes):
        print("Nothing deleted.")
        return
    with lab_lock():  # not while waiting for an answer, so what was listed is looked at again
        still = unused_sandboxes()
        safe, kept = keep_unfetched_clones([name for name in old if name in still])
        errors = []
        remove_sandboxes(errors, safe)
        errors.extend(kept)
        print("\n".join(errors) or f"Removed {len(safe)} sandbox(es).")
        if errors:
            sys.exit(1)

def uninstall_command():
    """How to remove the program itself: uv and pipx each leave a file of their own in the environment they make."""
    for made_by, command in (("uv-receipt.toml", "uv tool uninstall"), ("pipx_metadata.json", "pipx uninstall")):
        if (Path(sys.prefix) / made_by).is_file():
            return f"{command} dr-tako"
    return "pip uninstall dr-tako"

def uninstall(yes=False):
    """Remove everything the lab put on this computer, except your data folder and the sbx settings other tools may use."""
    running, known = sessions(), known_sandboxes()
    lab_providers = [name for name in sandboxes.providers() if name.startswith("dr-tako-")]
    print("This will:\n"
          f"  - stop {len(running)} running session(s)\n"
          f"  - delete {len(known)} sandbox(es) of the lab and the work inside them (clone commits are fetched first)\n"
          "  - delete the Grafana and Prometheus Docker volumes of this data folder (dashboards, history)\n"
          f"  - remove {len(lab_providers)} sbx model provider(s) starting `dr-tako-`: {', '.join(lab_providers) or 'none'}\n"
          f"It keeps {paths.HOME} (settings, logs, secrets) and your other sbx settings.")
    if not confirmed("Go ahead?", yes):
        print("Nothing changed.")
        return
    errors = []
    try:
        if sessions():  # looked at again: one may have started or stopped since the question
            stop(everything=True, remove=True)
    except ValueError as error:
        errors.append(str(error))
    with lab_lock():
        safe, kept = keep_unfetched_clones(known_sandboxes())
        remove_sandboxes(errors, safe)
        errors.extend(kept)
        try:
            compose_runner(settings.load()["grafana"])("down", "--volumes", timeout=300)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            errors.append(f"Docker volumes: {error}")
        try:
            remaining = {name: value for name, value in sandboxes.providers().items() if not name.startswith("dr-tako-")}
            if len(remaining) != len(sandboxes.providers()):
                sandboxes.cli("sbx", "settings", "set", "model.providers", json.dumps(remaining, separators=(",", ":")))
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            errors.append(f"sbx providers: {error}")
    print("\n".join(errors) or "Removed the lab's sandboxes, volumes and providers.")
    print("What is left for you, if nothing else uses it:\n"
          "  sbx settings unset feature.model && sbx settings unset model.server.enabled && sbx daemon restart\n"
          f"  {uninstall_command()}\n  rm -r {shlex.quote(str(paths.HOME))}")
    if errors:
        sys.exit(1)

def remove_named(names, discard=False):
    """Delete some of the lab's sandboxes, never any other, after fetching the commits of clones."""
    with lab_lock():
        known = known_sandboxes()
        unknown = [name for name in names if name not in known]
        if unknown:
            raise ValueError(f"Not a sandbox of this lab: {', '.join(unknown)}")
        busy = sandbox_names(sessions()) & set(names)
        if busy:
            raise ValueError(f"In use by a running session: {', '.join(busy)}. Run `dr-tako stop` first.")
        safe, kept = keep_unfetched_clones(names, discard)
        errors = []
        remove_sandboxes(errors, safe)
        errors.extend(kept)
        print("\n".join(errors) or f"Removed {len(safe)} sandbox(es).")
        if errors:
            sys.exit(1)

# --- stop -------------------------------------------------------------------

def remove_sandboxes(errors, names=None):
    known = known_sandboxes()
    remaining = [name for name in known if names is not None and name not in names]
    for name in (known if names is None else names):
        result = sandboxes.cli("sbx", "rm", "--force", name, check=False, capture=True, timeout=120)
        sandboxes.cli("sbx", "mcp", "rm", "--force", name, check=False, capture=True, timeout=60)
        if result.returncode and "not found" not in result.stderr.lower():
            errors.append(f"remove {name}: {result.stderr.strip()[-200:]}")
            remaining.append(name)
        else:
            forget_records(name)
    save_known(remaining)
    write_json(RUN / "origins.json", {name: origin for name, origin in origins().items() if name in remaining})

def stop(remove=False, everything=False, folder=None, session_id=None):
    """Stop the only session, or the ones of `folder`, or all of them, or exactly `session_id`. `remove` also deletes their sandboxes;
    with `everything`, every sandbox of the lab."""
    with lab_lock():
        running = sessions()
        if session_id and session_id not in {m["id"] for m in running}:
            raise ValueError("That session is no longer running.")
        if not running:
            if not remove:
                print("No session is running.")
            elif not everything:
                print("No session is running. To delete every sandbox of the lab: dr-tako stop --all --remove")
            else:
                safe, kept = keep_unfetched_clones(known_sandboxes())
                errors = []
                remove_sandboxes(errors, safe)
                errors.extend(kept)
                print("\n".join(errors) or "Removed the lab's sandboxes.")
                if errors:
                    raise ValueError("Some sandboxes were not removed.")
            return []
        if session_id:
            chosen = [m for m in running if m["id"] == session_id]
        else:
            chosen = running if everything or len(running) == 1 else [m for m in running if m.get("project") == folder]
        if not chosen:
            listed = "".join(f"\n  {describe(manifest)}" for manifest in running)
            raise ValueError(f"Several sessions are running and none is for this folder:{listed}\n"
                             "Run this from a project's folder, or use `dr-tako stop --all`.")
        if len(chosen) == len(running):
            halt_for_stop([])  # no call may run while the sandboxes are going down
        incomplete = []
        reports = [_stop(manifest, remove, incomplete) for manifest in chosen]
        if everything and remove:
            safe, kept = keep_unfetched_clones([n for n in known_sandboxes() if n not in sandbox_names(sessions())])
            errors = []
            remove_sandboxes(errors, safe)
            errors.extend(kept)
            print("\n".join(errors), end="" if not errors else "\n")
            incomplete += errors
        if incomplete:
            raise ValueError("Stop is incomplete: see the notes above.")
        return reports

def halt_for_stop(errors):
    try:
        if not lab.halted():
            lab.halt()
            sessionlog.private_write(RUN / "halted-by-stop", last_halt() + "\n")
    except Exception as error:
        errors.append(f"halt tool calls: {type(error).__name__}: {error}"[:500])

def clone_refs(repository, name):
    found = sandboxes.cli("git", "-C", repository, "for-each-ref", "--format=%(objectname) %(refname)",
                          f"refs/sandboxes/{name}/", capture=True, timeout=60).stdout
    return {line.split(" ", 1)[1]: line.split(" ", 1)[0] for line in found.splitlines() if " " in line}

def fetch_branches(repository, name):
    """The branches of a running sandbox's clone, under refs/sandboxes/. No tags: those would be yours."""
    sandboxes.cli("git", "-C", repository, "fetch", "--quiet", "--no-tags", f"sandbox-{name}", capture=True, timeout=300)

def fetch_clones(manifest):
    """Bring a clone's commits into your repository. The host's remote for a sandbox exists only while it runs, so
    this happens before it is stopped. Returns the sandboxes whose commits could not be fetched."""
    failed = []
    for record in manifest["resources"]:
        first = (record["box"]["folders"] or [""])[0]
        if not first.endswith(":clone"):
            continue
        repository, name = first.rsplit(":", 1)[0], record["name"]
        try:
            if name not in sandboxes.states():
                continue  # it was never created: nothing to fetch
            if sandboxes.states().get(name) != "running":
                sandboxes.cli("sbx", "exec", name, "true", capture=True, timeout=120)  # starts it, and its remote
            before = clone_refs(repository, name)
            fetch_branches(repository, name)
            changed = [ref for ref, sha in clone_refs(repository, name).items() if before.get(ref) != sha]
        except Exception as error:
            failed.append(name)
            print(f"Could not fetch the commits of {name} into {repository}: {error}", file=sys.stderr)
            continue
        if changed:
            print(f"Fetched new commits from the clone of {repository}. Review them, then merge if you want:")
            for ref in changed:
                print(f"  git -C {shlex.quote(repository)} log --oneline HEAD..{ref}")
        else:
            print(f"The clone of {repository} has no new commits. Work that is not committed is not fetched.")
    return failed

def _stop(manifest, remove=False, incomplete=None):
    """Stop one session and write its log. What could not be done is added to `incomplete`."""
    errors = manifest["errors"]
    others = [other for other in sessions() if other["id"] != manifest["id"]]
    names = sorted(sandbox_names([manifest]))

    def step(label, action):
        try:
            return action()
        except Exception as error:
            errors.append(f"{label}: {type(error).__name__}: {error}"[:500])
            return None

    # Marked first: from now on no call of this session is sent, even one authorised a moment ago.
    step("mark stopping", lambda: (manifest.update(stopping=True, state="stopping"), save_manifest(manifest)))
    # With other sessions running, only this sandbox's requests are cancelled; the last one halts the lab.
    if others:
        step("cancel requests", lambda: [lab.cancel_session(name) for name in names])
    else:
        halt_for_stop(errors)

    def end_netwatch():
        with netwatch_lock(manifest["id"]):  # wait for a sample in progress; no new one can start
            for name in names:
                (lab.STATE / "network" / f"{name}.json").unlink(missing_ok=True)
    step("stop network collector", end_netwatch)
    unfetched = step("fetch clones", lambda: fetch_clones(manifest)) or []
    unsaved = {}
    for record in manifest["resources"] if remove else []:  # before the sandbox is stopped
        first = (record["box"]["folders"] or [""])[0]
        if first.endswith(":clone") and record["name"] not in unfetched:
            reason = step(f"look for unsaved work in {record['name']}",
                          lambda: unsaved_work(record["name"], first.rsplit(":", 1)[0]))
            if reason:
                unsaved[record["name"]] = reason
    # sbx would keep added folders and websites on the sandbox, so they are taken back with the session.
    for entry in list(manifest.get("grants", [])):
        step(f"remove {entry['value']}", lambda entry=entry: take_back(manifest, entry))
    for name in names:
        step(f"stop {name}", lambda: sandboxes.cli("sbx", "stop", name, check=False, capture=True, timeout=180))
    still_running = []
    if names:
        states = step("list sandboxes", sandboxes.states)
        still_running = [name for name in names
                         if states is None or states.get(name) not in (None, "stopped", "created", "exited")]
        errors.extend(f"sandbox not confirmed stopped: {name}" for name in still_running)
    step("check Git files", lambda: report_git_files(manifest))
    step("record stop", lambda: lab.runtime_event("lab_stopped", {"session_id": manifest["id"]}))
    compose = None
    if manifest["monitoring"]:
        compose = step("prepare Grafana", lambda: compose_runner(manifest["grafana"])) or compose_by_name()
    # Read every log source before anything is torn down.
    entries, missing = sessionlog.collect(compose, manifest, time.time())
    grafana_down = True
    if manifest["monitoring"] and not any(other["monitoring"] for other in others):
        grafana_down = step("stop Grafana", lambda: compose("down")) is not None
    for name in unfetched:
        errors.append(f"kept {name}: its clone's commits could not be fetched; fetch them, then `dr-tako sandboxes rm {name}`")
    errors.extend(kept_message(name, reason) for name, reason in unsaved.items())
    if remove and not still_running:
        step("remove sandboxes", lambda: remove_sandboxes(errors, [n for n in names if n not in unfetched and n not in unsaved]))
    for name in names:
        (RUN / f"attach-{name}.command").unlink(missing_ok=True)
    if remove and not set(names) & set(known_sandboxes()):
        manifest["grants"] = []  # deleted with the sandbox
    report = sessionlog.write(LOGS / manifest["id"], manifest, entries, missing, time.time())
    if incomplete is not None and (still_running or not grafana_down or manifest.get("grants")
                                   or (remove and set(names) & set(known_sandboxes()))):
        incomplete.append(manifest["id"])
    if still_running or not grafana_down or manifest.get("grants"):
        save_manifest(manifest)
        print(f"Stop is incomplete; run `dr-tako stop` again. Log so far: {report}", file=sys.stderr)
    else:
        record_path(manifest["id"]).unlink(missing_ok=True)
        (RUN / f"netwatch-{manifest['id']}.lock").unlink(missing_ok=True)
        print(f"Stopped {describe(manifest)}. Session log: {report}")
    for item in errors + missing:
        print(f"  note: {item}", file=sys.stderr)
    return report
