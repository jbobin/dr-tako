"""Docker Sandboxes adapter. Commands are argument vectors built from validated lab.json data."""
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import urllib.request

from dr_tako import images
from dr_tako import paths
from dr_tako import settings

REGISTRATION = 4  # bump when the MCP server's arguments change, so sandboxes are recreated
ENDPOINTS = {"llamacpp": "http://127.0.0.1:8080/v1", "ollama": "http://127.0.0.1:11434/v1"}
SIGNPOSTS = ("CLAUDE.md", "AGENTS.md")  # what agents read in the folder they start in
SIGNPOST_MARK = "<!-- Written by Dr.Tako, and rewritten at each start. -->"
# What a hosted engine needs for its API and sign-in; all that "kit_hosts": "block" leaves open for it.
CLOUD_DOMAINS = {
    "openai": "api.openai.com:443,chatgpt.com:443,auth.openai.com:443",
    "anthropic": "api.anthropic.com:443,platform.claude.com:443,claude.com:443,claude.ai:443,console.anthropic.com:443",
}

def environment():
    """Child processes get only these variables, so no API key leaks into them."""
    keys = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "TERM", "TMPDIR", "DOCKER_HOST", "DOCKER_CONTEXT", "DR_TAKO_HOME",
            "DOCKER_CONFIG", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR",
            # Linux: where sbx and Docker keep their data, and the bus of the desktop's keyring.
            "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "DBUS_SESSION_BUS_ADDRESS"}
    return {name: value for name, value in os.environ.items() if name in keys or name.startswith("LC_")}

def executable(name):
    result = shutil.which(name)
    if not result:
        raise ValueError(f"{name} is not installed. See README.md.")
    return result

def cli(name, *args, capture=False, check=True, timeout=120):
    """`timeout` None only for what waits for you or downloads: a stuck `sbx` must not hold the lab's lock for ever."""
    return subprocess.run([executable(name), *args], env=environment(), check=check, text=True,
                          capture_output=capture, timeout=timeout)

# --- local models -----------------------------------------------------------

class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def local_opener():
    """For loopback model servers: no proxy, no redirects."""
    return urllib.request.build_opener(RejectRedirect(), urllib.request.ProxyHandler({}))

def get_models(engine):
    request = urllib.request.Request(ENDPOINTS[engine] + "/models", headers={"Accept": "application/json"})
    try:
        with local_opener().open(request, timeout=4) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            return []
        data = json.loads(raw)
        return [row["id"] for row in data.get("data", []) if isinstance(row, dict) and isinstance(row.get("id"), str)][:30]
    except (OSError, ValueError, TypeError, AttributeError):
        return []

def discover():
    return {"os": platform.system(), "architecture": platform.machine(), "logical_cpus": os.cpu_count(),
            "installed": {name: bool(shutil.which(name)) for name in ("sbx", "docker", "ollama", "llama-server")},
            "models": {engine: get_models(engine) for engine in ENDPOINTS}}

# --- host settings ----------------------------------------------------------

def check_sbx():
    if cli("sbx", "settings", "get", "ssh.agentForwardingEnabled", capture=True).stdout.strip().lower() != "false":
        raise ValueError("Disable SSH forwarding and restart the sbx daemon as explained in the README.")

def gateway_provider(url=None):
    """The name sbx keeps the gateway's key under, its own for each data folder and address: a new address, or
    another lab, never gets the key typed for this one."""
    url = url or (settings.load()["gateway"] or {}).get("url", "")
    return "dr-tako-gateway-" + hashlib.sha256(f"{paths.HOME}\n{url}".encode()).hexdigest()[:10]

def provider_id(box):
    engine = box["engine"]
    if engine == "gateway":
        return gateway_provider()
    if engine != "llamacpp":
        return engine
    return "dr-tako-llamacpp-" + hashlib.sha256(ENDPOINTS[engine].encode()).hexdigest()[:10]

def host_settings(box):
    """sbx settings and custom model provider needed to route this sandbox's model."""
    engine = box["engine"]
    remote = engine in settings.REMOTE_ENGINES
    if engine == "builtin" or (remote and box["model"] is None):
        return {}, None
    wanted = {"platform.allowExperimentalFeatures": "true", "feature.model": "true"}
    custom = None
    if engine == "llamacpp":
        custom = (provider_id(box), {"url": ENDPOINTS[engine], "wire": "openai"})
    if engine == "gateway":
        gateway = settings.load()["gateway"]
        if not gateway:
            raise ValueError("lab.json has no gateway.")
        custom = (gateway_provider(gateway["url"]), {"url": gateway["url"], "wire": gateway["wire"]})
    if engine in ("llamacpp", "gateway") or remote:
        wanted["model.server.enabled"] = "true"
    return wanted, custom

def get_setting(key):
    return cli("sbx", "settings", "get", key, capture=True).stdout.strip()

def parse_flag(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return None

def setting_matches(key, raw, desired):
    if key != "feature.model":
        return raw == desired
    # sbx 0.57 reports this one as a structured feature flag.
    value = parse_flag(raw)
    if isinstance(value, dict):
        value = value.get("enabled")
    return type(value) is bool and value == (desired == "true")

def setting_value(key, raw, desired):
    value = parse_flag(raw) if key == "feature.model" else None
    if isinstance(value, dict):
        return json.dumps({**value, "enabled": desired == "true"}, separators=(",", ":"))
    return desired

def has_secret(name):
    """Whether sbx holds a key under this name. The key itself is never read."""
    return any(name in line.split() for line in cli("sbx", "secret", "ls", capture=True).stdout.splitlines())

def providers():
    existing = json.loads(get_setting("model.providers") or "{}") or {}
    if not isinstance(existing, dict):
        raise ValueError("Cannot safely read the existing sbx provider settings.")
    return existing

def listing():
    """Every sandbox sbx knows, by name."""
    listing = json.loads(cli("sbx", "ls", "--json", capture=True, timeout=60).stdout or "[]")
    if isinstance(listing, dict):
        listing = listing.get("sandboxes", listing.get("data"))
    if not isinstance(listing, list) or any(not isinstance(item, dict) for item in listing):
        raise ValueError("Cannot verify sandbox state.")
    return {item.get("name"): item for item in listing}

def states():
    return {name: str(item.get("status", item.get("state", ""))).lower() for name, item in listing().items()}

def configure_host(box):
    """Apply model routing, keeping other providers, and restart sbx only when no sandbox is active."""
    wanted, custom = host_settings(box)
    changes = []
    if custom:
        ident, definition = custom
        existing = providers()
        # The gateway's entry is the lab's own, so an edited URL replaces it.
        if not ident.startswith("dr-tako-gateway-") and ident in existing and existing[ident] != definition:
            raise ValueError("A different provider already has the generated ID.")
        if existing.get(ident) != definition:
            changes.append(("model.providers", json.dumps({**existing, ident: definition}, separators=(",", ":"))))
    for key, desired in wanted.items():
        raw = get_setting(key)
        if not setting_matches(key, raw, desired):
            changes.insert(0, (key, setting_value(key, raw, desired)))
    if not changes:
        return
    # Checked before anything is written: settings left without their restart would look applied next time.
    if any(state not in {"stopped", "created", "exited"} for state in states().values()):
        raise ValueError("This model needs sbx to restart, which would interrupt the running sandboxes. Stop them "
                         "(`dr-tako stop --all`, and `sbx stop` for any other) and run again.")
    for key, value in changes:
        cli("sbx", "settings", "set", key, value)
    cli("sbx", "daemon", "restart")

def check_host(box):
    wanted, custom = host_settings(box)
    if any(not setting_matches(key, get_setting(key), value) for key, value in wanted.items()):
        raise ValueError("Host model routing is not configured.")
    if custom and providers().get(custom[0]) != custom[1]:
        raise ValueError("The model endpoint is not registered with sbx.")

# --- sandboxes --------------------------------------------------------------

def resource_name(agent, box):
    """Changing any setting yields a new sandbox."""
    # The default host_services is left out, so sandboxes made before the setting existed keep their name.
    # Skills are copied in at each start, so naming another folder keeps the sandbox and its work.
    named = {k: v for k, v in box.items() if k != "skills" and (k, v) != ("host_services", [settings.MODEL_SERVICE])
             and (k not in settings.OPTIONAL_FIELDS or v != settings.OPTIONAL_FIELDS[k])}
    text = f"{paths.HOME}\n{REGISTRATION}\n{agent}\n{json.dumps(named, sort_keys=True)}"
    if box["engine"] == "gateway":  # made with that provider, so another address is another sandbox
        text += f"\n{gateway_provider()}"
    return "dr-tako-" + hashlib.sha256(text.encode()).hexdigest()[:16]

def network_rules_of(name):
    listing = json.loads(cli("sbx", "policy", "ls", name, "--json", capture=True, timeout=60).stdout)
    return [rule for rule in listing["rules"] if rule.get("resource_type") == "network"]

def covers(pattern, rule):
    """Would denying `pattern` also deny the allowed `rule` (host:port)?"""
    host, port = rule.rsplit(":", 1)
    denied, _, denied_port = pattern.partition(":")
    if denied_port and denied_port != port:
        return False
    return host.endswith(denied.lstrip("*")) if denied.startswith("*") else host == denied

def kit_allowed(name):
    """The hosts the agent's kit opens in this sandbox."""
    return sorted({host.lower() for rule in network_rules_of(name)
                   if rule["decision"] == "allow" and rule["name"].startswith("kit:") for host in rule["resources"]})

def apply_blocks(name, box, agent=None):
    """Add the deny rules lab.json asks for, then confirm they are all present."""
    wanted = settings.block_rules(box["block"])
    # An unlisted model service is denied. A listed one is never denied here, although sbx adds it to the
    # kit's hosts once you allow it.
    if not box["host_services"]:
        wanted.append(settings.MODEL_SERVICE)
    if not wanted and box["kit_hosts"] == "keep":
        return []
    rules = network_rules_of(name)
    if box["kit_hosts"] == "block":
        kit = [host.lower() for rule in rules if rule["decision"] == "allow" and rule["name"].startswith("kit:")
               for host in rule["resources"]]
        if not kit and agent != "shell":  # only the plain shell has no hosts of its own
            raise ValueError(f"Cannot read the kit's allowed hosts for {name}; refusing to continue.")
        allowed = settings.egress_rules(box["egress"])
        if box["engine"] in settings.REMOTE_ENGINES and box["model"] is None:
            allowed += CLOUD_DOMAINS[box["engine"]].split(",")
        for host in kit:
            clash = [rule for rule in allowed if rule != host and covers(host, rule)]
            if clash:
                raise ValueError(f"Blocking the kit's {host} would also block your egress entry {clash[0]}.")
        wanted += [host for host in kit if host not in allowed and host not in wanted and host not in box["host_services"]]

    def denied():
        return {host.lower() for rule in network_rules_of(name)
                if rule["decision"] == "deny" and rule.get("scope") == f"sandbox:{name}" for host in rule["resources"]}
    missing = [host for host in wanted if host not in denied()]
    if missing:
        cli("sbx", "policy", "deny", "network", "--sandbox", name, ",".join(missing), capture=True)
        still = [host for host in missing if host not in denied()]
        if still:
            raise ValueError(f"sbx did not record the block for: {', '.join(still[:5])}")
    return wanted

def scratch_folder(name):
    return paths.RUN / "workspaces" / name

def starts_in_scratch(box):
    """When the first folder, the project, is read only, the agent starts in an empty folder of the lab's."""
    return bool(box["folders"]) and box["folders"][0].endswith(":ro")

def mounts(name, box, servers):
    """`sbx create` arguments for the shared folders, and whether the first is a clone. The first one must be
    writable, which a clone is: the agent works in its own copy."""
    # Checked again here: a folder may have become a link since lab.json was saved.
    folders = sorted((settings.shared_folder(entry, servers) for entry in box["folders"]), key=lambda f: f[1] == "ro")
    if starts_in_scratch(box):
        scratch = scratch_folder(name)
        scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
        folders.insert(0, (str(scratch), "rw"))
    # sbx wants the clone's folder without ":ro": it makes the source read only itself, and refuses ":ro" there.
    return [path + (":ro" if access == "ro" else "") for path, access in folders], \
        any(access == "clone" for _, access in folders)

def _ours(path):
    """Whether a note can be written at `path`: nothing is there, or a link, or a note of the lab's."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return True
    if stat.S_ISLNK(mode):
        return True
    if not stat.S_ISREG(mode):
        return False
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        return stream.readline(200).rstrip() == SIGNPOST_MARK.encode()

def signpost(name, box, servers, added=()):
    """For a sandbox whose agent starts in the scratch folder: link there every shared folder, those `added` while
    running too, and say where they are. Returns the link names. The agent can write in that folder, so nothing found
    in it is followed; which links are the lab's is recorded outside it."""
    folders = [settings.shared_folder(entry, servers) for entry in (*box["folders"], *added)]
    scratch = scratch_folder(name)
    scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = paths.RUN / "signposts" / f"{name}.json"
    record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    made = json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
    for link, target in made.items():
        if os.path.islink(scratch / link) and os.readlink(scratch / link) == target:
            (scratch / link).unlink()
    links = {}
    for folder, _ in folders:
        base = os.path.basename(folder)
        candidate, number = base, 1
        while (candidate in (*SIGNPOSTS, *links)
               or (os.path.lexists(scratch / candidate) and not os.path.islink(scratch / candidate))):
            number += 1
            candidate = f"{base}-{number}"
        (scratch / candidate).unlink(missing_ok=True)
        os.symlink(folder, scratch / candidate)
        links[candidate] = folder
    record.write_text(json.dumps(links), encoding="utf-8")
    listed = "".join(f"- `{folder}` ({'read only' if access == 'ro' else 'read and write'}), also `./{link}/`\n"
                     for (folder, access), link in zip(folders, links))
    note = (f"{SIGNPOST_MARK}\n# Your files are not in this folder\n\nThe user shared:\n\n{listed}\n"
            "Write your own files here, in the folder you started in, or in a folder marked read and write.\n")
    project = folders[0][0] if box["folders"] else None
    own = [f"`{project}/{title}`" for title in SIGNPOSTS if project and os.path.isfile(f"{project}/{title}")]
    if own:
        note += f"\nBefore you start, read the project's instructions and follow them: {', '.join(own)}.\n"
    for title in SIGNPOSTS:
        if _ours(scratch / title):
            (scratch / title).unlink(missing_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(scratch / title, flags, 0o600), "w", encoding="utf-8") as stream:
                stream.write(note)
    return list(links)

# The program each agent's image must hold, for the check on a custom image.
AGENT_PROGRAMS = {"claude": "claude", "codex": "codex", "opencode": "opencode", "copilot": "copilot",
                  "cursor": "cursor-agent"}

# Cursor's kit is the one that does not connect the agent to sbx's MCP gateway, so the lab writes the entry.
CURSOR_SETUP = """test -n "$MCP_GATEWAY_URL" && mkdir -p ~/.cursor && test ! -e ~/.cursor/mcp.json && cat > ~/.cursor/mcp.json <<END
{"mcpServers": {"mcp-gateway": {"url": "$MCP_GATEWAY_URL", "headers": {"Authorization": "Bearer proxy-managed"}}}}
END"""

def register_tools(name, agent, servers=None):
    """The sandbox's MCP server: the lab itself, run on your computer by sbx."""
    # The tool servers this sandbox may use are fixed here, as its other settings are. "+": sbx splits at commas.
    only = "" if servers is None else f",--servers={'+'.join(servers)}"
    cli("sbx", "mcp", "add", name, "--command", sys.executable, "--dir", str(paths.HOME),
        f"--args=-I,-m,dr_tako.lab,mcp,--home,{paths.HOME},--agent,{agent},--agent-label,{name}{only}")

def kit_reference(name, agent):
    """The exact version of the agent's kit a sandbox was made from, or None."""
    try:
        kits = json.loads(cli("sbx", "inspect", name, "--json", capture=True, timeout=60).stdout)["kits"]
        return next(kit for kit in kits if f"/{agent}@sha256:" in kit and images.REFERENCE.fullmatch(kit))
    except (subprocess.SubprocessError, ValueError, KeyError, TypeError, StopIteration):
        return None

def update_image(agent):
    """Make a throwaway sandbox from the newest kit, which downloads it, and pin that version. Returns it."""
    check_sbx()
    name = "dr-tako-update-" + hashlib.sha256(f"{paths.HOME}\n{agent}".encode()).hexdigest()[:12]
    scratch = paths.RUN / "workspaces" / name  # sbx always shares a folder, so an empty one
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(mode=0o700, parents=True)
    cli("sbx", "rm", "--force", name, check=False, capture=True, timeout=300)  # left by an interrupted update
    try:
        cli("sbx", "create", agent, str(scratch), "--name", name, "--skills", "off", "--static-mcp", "none",
            "--cpus", "1", "--memory", "2048m", timeout=None)
        found = kit_reference(name, agent)
        if not found:
            raise ValueError(f"sbx did not say which version of {agent} it used.")
        images.save(agent, found)
        return found
    finally:
        if cli("sbx", "rm", "--force", name, check=False, capture=True, timeout=300).returncode:
            print(f"If the temporary sandbox is left over, delete it: sbx rm --force {name}")
        shutil.rmtree(scratch, ignore_errors=True)

def refresh_policy():
    """Have sbx fetch its policy again. After the computer slept, sbx can refuse every folder until it has. Returns
    None, or why it failed: a start goes on without it, as sbx may still work offline."""
    try:
        done = cli("sbx", "policy", "refresh", capture=True, check=False, timeout=30)
    except subprocess.TimeoutExpired:
        return "no answer from sbx in 30 seconds"
    except (OSError, ValueError) as error:
        return str(error)
    if done.returncode == 0:
        return None
    return " ".join((done.stderr.strip() or done.stdout.strip() or "no reason given").split())[-300:]

def launch(agent, box, servers):
    check_sbx()
    check_host(box)
    name = resource_name(agent, box)
    folders, clone = mounts(name, box, servers)
    register_tools(name, agent, box["servers"])
    # Denied from the first instant. The kit's own hosts are only known once the sandbox exists.
    denied = settings.block_rules(box["block"]) + ([] if box["host_services"] else [settings.MODEL_SERVICE])
    # The version used last time comes from sbx's cache, or is downloaded again if it was deleted there.
    pinned = None if box["image"] else images.reference(agent)
    create = ("sbx", "create", pinned or agent, *folders, "--name", name, "--skills", "off", "--static-mcp", name,
        "--cpus", str(box["cpus"]), "--memory", f"{box['memory_mb']}m",
        *(["--pull", "missing"] if pinned else []),
        # sbx has its own image store: an image loaded with `sbx template load` is used, else it is pulled.
        *(["-t", box["image"], "--pull", "missing"] if box["image"] else []),
        *(["--clone"] if clone else []),
        *(part for port in box["ports"] for part in ("--publish", f"127.0.0.1:{port}:{port}")),
        *(part for host in denied for part in ("--deny-network", host)))
    try:
        cli(*create, timeout=None)
    except subprocess.CalledProcessError:
        if pinned:
            print(f"This used the cached version of {agent}. To fetch the newest one: dr-tako update {agent}")
        raise ValueError("sbx could not create the sandbox. Its own message is in the output above.") from None
    if not pinned and not box["image"]:
        found = kit_reference(name, agent)
        if found:
            images.save(agent, found)
    allowed = []
    if box["egress"]:
        allowed.append(",".join(settings.egress_rules(box["egress"])))
    if box["engine"] in settings.REMOTE_ENGINES and box["model"] is None:
        allowed.append(CLOUD_DOMAINS[box["engine"]])
    for rules in allowed:
        cli("sbx", "policy", "allow", "network", "--sandbox", name, rules)
    apply_blocks(name, box, agent)
    if box["image"] and agent in AGENT_PROGRAMS:
        found = cli("sbx", "exec", name, "sh", "-c", f"command -v {AGENT_PROGRAMS[agent]}", capture=True, check=False,
                    timeout=120)
        if found.returncode:
            print(f"Warning: image {box['image']} has no `{AGENT_PROGRAMS[agent]}`, so {agent} will not start in it. "
                  f"Build it FROM the image sbx uses for {agent} (shown by `sbx create`).")
    if agent == "cursor":
        cli("sbx", "exec", name, "sh", "-c", CURSOR_SETUP, capture=True, timeout=300)
    return name

def reload_tools(name):
    """sbx keeps a sandbox's MCP process, and the tool list it gave, across sandbox restarts. Loading it again
    starts a fresh one, so changes to lab.json's servers apply."""
    cli("sbx", "mcp", "unload", name, "--sandbox", name, check=False, capture=True, timeout=60)
    cli("sbx", "mcp", "load", name, "--sandbox", name, capture=True, timeout=120)

def attach(agent, box):
    check_sbx()
    check_host(box)
    args = ["run", "--name", resource_name(agent, box)]
    if box["model"] is not None:
        args += ["--provider", provider_id(box), "--model", box["model"]]
    cli("sbx", *args, timeout=None)
