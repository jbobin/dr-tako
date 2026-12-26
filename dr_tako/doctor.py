"""Check what `dr-tako run` needs, and say how to fix what is missing."""
import json
import os
from pathlib import Path
import shutil
import sys

from dr_tako import gateway
from dr_tako import images
from dr_tako import reconcile
from dr_tako import sandboxes
from dr_tako import session
from dr_tako import settings

TESTED_SBX = "0.57"  # the sbx major.minor the lab was last verified against

def sbx_checks():
    """(state, text) pairs; state is "ok", "warn" or "fail"."""
    if not shutil.which("sbx"):
        yield "fail", "Docker Sandboxes (sbx) is not installed: https://docs.docker.com/sandboxes-cli/install/"
        return
    if sys.platform == "linux" and not os.access("/dev/kvm", os.R_OK | os.W_OK):
        yield "fail", "KVM is not usable: sudo usermod -aG kvm $USER, then sign out and back in"
    report = sandboxes.cli("sbx", "diagnose", "--json", capture=True, check=False, timeout=120)
    checks = json.loads(report.stdout)["checks"]
    bad = [check for check in checks if check["status"] in ("fail", "warn")]
    for check in bad:
        hint = check.get("hint") or "see `sbx diagnose`"
        yield check["status"], f"sbx, {check['name']}: {check['message']}. {hint}"
    version = next((check["message"] for check in checks if check["id"] == "binary-version"), "?")
    if not bad:
        yield "ok", f"sbx {version}: daemon healthy, signed in"
    if version.lstrip("v").split(".")[:2] != TESTED_SBX.split("."):
        yield "warn", (f"sbx {version} was not tested with this lab ({TESTED_SBX}.x). If something fails, "
                       "run `python3 tests/live_smoke.py` from the source folder.")
    forwarding = sandboxes.get_setting("ssh.agentForwardingEnabled").lower()
    if forwarding != "false":
        yield "fail", ("SSH agent forwarding is on: sbx settings set ssh.agentForwardingEnabled false "
                       "&& sbx daemon restart")
    else:
        yield "ok", "SSH agent forwarding is off"

def docker_checks(document):
    if not document["grafana"]["enabled"]:
        return
    for command, problem in ((("docker", "info"), "Docker is not running: start Docker Desktop or the daemon"),
                             (("docker", "compose", "version"), "Docker Compose is missing: install the plugin")):
        try:
            done = sandboxes.cli(*command, capture=True, check=False, timeout=60).returncode == 0
        except (OSError, ValueError):
            done = False
        yield ("ok", " ".join(command) + " works") if done else ("warn", problem + ". Until then `run` starts without Grafana")

def model_checks(document):
    served = {}
    # Before the first run, the agent that a plain `dr-tako run` starts.
    used = {origin["agent"] for origin in session.origins().values()} or {session.DEFAULT_AGENT}
    for agent, box in document["sandboxes"].items():
        engine, model = box["engine"], box["model"]
        if engine == "builtin":
            continue  # its own account, signed in inside the agent
        if engine in settings.LOCAL_ENGINES:
            served.setdefault(engine, sandboxes.get_models(engine))
            if model in served[engine] or f"{model}:latest" in served[engine]:
                yield "ok", f"{agent}: {model} is served at {sandboxes.ENDPOINTS[engine]}"
            else:
                yield "fail" if agent in used else "warn", (
                               f"{agent}: {model} is not served at {sandboxes.ENDPOINTS[engine]}: start it, "
                               "or run `dr-tako setup`")
        elif engine == "gateway":
            key = sandboxes.gateway_provider()
            yield (("ok", f"{agent}: company gateway, with a key") if sandboxes.has_secret(key) else
                   ("warn", f"{agent}: no key for the company gateway. If it needs one: sbx secret set {key}"))
        else:
            yield "ok", (f"{agent}: your {engine} account. Sign in inside the agent, or once: "
                         f"sbx secret set {engine}")

def server_checks(document):
    for name, server in document["servers"].items():
        if "command" in server:
            program = settings.resolve_command(server["command"])[0]
            if not os.path.isabs(program) or not os.access(program, os.X_OK):
                yield "fail", f"server {name}: {server['command'][0]} is not an executable program"
                continue
        try:
            gateway.secrets_for(name)
            yield "ok", f"server {name}: " + ("program found" if "command" in server else f"remote, {server['url']}")
        except ValueError as error:
            yield "fail", f"server {name}: {error}"

def network_checks():
    warning = reconcile.global_warning()
    if warning:
        yield "warn", warning

def image_checks():
    message = images.warning()
    if message:
        yield "warn", message
    elif images.load():
        yield "ok", f"cached agent images are under {images.DAYS} days old"

def folder_check(folder):
    try:
        settings.shared_folder(f"{folder}:rw", settings.load()["servers"])
        yield "ok", f"this folder can be shared: {folder}"
    except ValueError as error:
        yield "warn", f"this folder cannot be shared ({error}) Use `dr-tako run --no-folder` here."

def collect(groups):
    found = []
    for group in groups:
        try:
            found.extend(group)
        except Exception as error:  # one broken check must not hide the others
            found.append(("fail", f"check failed: {type(error).__name__}: {error}"[:300]))
    return found

def run(folder=None):
    """Print every check. True when nothing failed."""
    try:
        document = settings.load()
        results = [("ok", f"{settings.PATH} is valid")]
    except (OSError, ValueError) as error:
        document, results = None, [("fail", f"{settings.PATH}: {error}")]
    groups = [sbx_checks(), network_checks(), image_checks()]
    if document:
        groups += [docker_checks(document), model_checks(document), server_checks(document),
                   folder_check(folder or Path.cwd())]
    results += collect(groups)
    for state, text in results:
        print({"ok": "ok    ", "warn": "warn  ", "fail": "FAIL  "}[state] + text)
    return all(state != "fail" for state, _ in results)
