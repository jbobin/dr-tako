"""lab.json: the single, strictly validated configuration of sandboxes, permissions and Grafana."""
import copy
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.parse

from dr_tako import paths

PATH = paths.CONFIG
# sbx's model service on your computer: the only host service a sandbox can use. sbx asks you before allowing it.
MODEL_SERVICE = "localhost:17434"
DASHBOARD = paths.PACKAGE / "monitoring" / "dashboards" / "dr-tako.json"

# The agents, named as `sbx` names them.
# Those that can use the model you choose -> remote engines they can use with their own default model (model: null).
MODEL_AGENTS = {"claude": ("anthropic",), "codex": ("openai",), "opencode": ("openai", "anthropic")}
# Those that only use their own account, if any (engine "builtin") -> their default kit_hosts. Copilot and Cursor
# cannot work without the hosts their kit opens; a plain shell needs none.
OWN_ACCOUNT_AGENTS = {"shell": "block", "copilot": "keep", "cursor": "keep"}
OWN_MODEL_AGENTS = ("opencode",)  # may also be "builtin": the models and providers the agent brings itself
AGENTS = (*MODEL_AGENTS, *OWN_ACCOUNT_AGENTS)
LOCAL_ENGINES = ("llamacpp", "ollama")
REMOTE_ENGINES = ("openai", "anthropic")
# "gateway": the LLM gateway in lab.json. "builtin": the agent's own account.
ENGINES = (*LOCAL_ENGINES, *REMOTE_ENGINES, "gateway", "builtin")
BUILTIN_TOOLS = ("request_status",)  # every other tool comes from a server in lab.json
POLICY_VERSION = 2
MODES = ("allow", "approval", "deny")
SANDBOX_FIELDS = ("engine", "model", "cpus", "memory_mb", "context_tokens", "egress", "host_services", "kit_hosts",
                  "block", "folders", "image", "ports", "servers", "skills")
# Fields added later: a file without them means these values, and they are left out of the file when they are these.
OPTIONAL_FIELDS = {"image": None, "ports": [], "servers": None, "skills": None}  # servers None: every tool server
# A gateway tool is "<server>__<tool>". Server names have no "_", so the split is unambiguous.
SERVER_NAME = r"[a-z0-9][a-z0-9-]{0,23}"
EXTERNAL_TOOL = SERVER_NAME + r"__[A-Za-z0-9_-]{1,64}"
CHOICES = {
    "engine": ENGINES,
    "wire": ("openai", "anthropic"),
    "refresh": ("5s", "10s", "30s", "1m"),
    "time_range": ("15m", "1h", "6h", "24h", "7d"),
    "tool_mode": MODES,
    "kit_hosts": ("keep", "block"),
    **{tool: ("allow", "deny") for tool in BUILTIN_TOOLS},
}
# Never shared, nor anything inside: the system and the programs you run from it. One list for macOS and Linux;
# a folder that does not exist on this system is ignored.
SYSTEM_TREES = ("/System", "/Library", "/Applications", "/private/etc", "/private/var/db", "/private/var/root",
                "/usr", "/bin", "/sbin", "/opt", "/dev",
                "/boot", "/etc", "/proc", "/sys", "/root", "/lib", "/lib32", "/lib64", "/snap",
                "/var/lib", "/var/log", "/var/cache", "/var/spool",
                "/run/user", "/run/systemd", "/run/dbus", "/run/docker", "/run/containerd", "/run/podman")
# Not shared as a whole, though a folder inside one may be: other programs keep their files there.
SHARED_PARENTS = ("/private/tmp", "/private/var", "/private/var/tmp", "/private/var/folders", "/Volumes",
                  "/tmp", "/var", "/var/tmp", "/run", "/run/media", "/media", "/mnt", "/srv", "/home")
PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")

def _exact(value, keys, where):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"{where} must contain exactly: {', '.join(sorted(keys))}.")

def _integer(value, low, high, where):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{where} must be an integer from {low} to {high}.")

def _boolean(value, where):
    if type(value) is not bool:
        raise ValueError(f"{where} must be true or false.")

def _choice(value, key, where):
    if value not in CHOICES[key]:
        raise ValueError(f"{where} must be one of {', '.join(CHOICES[key])}.")

def canonical(value):
    """One spelling per destination, so rules compare: lower case, no trailing dot, the port as a plain number."""
    host, colon, port = value.lower().partition(":")
    return host.rstrip(".") + (f":{int(port)}" if colon else "")

def egress_rules(values):
    """Exact public host:port rules only, so no sandbox can be granted host services."""
    if not isinstance(values, list) or len(values) > 20:
        raise ValueError("Provide at most 20 exact outbound host:port rules.")
    rules = []
    for value in values:
        match = isinstance(value, str) and re.fullmatch(r"([a-zA-Z0-9][a-zA-Z0-9.-]{0,252}):(\d{1,5})", value)
        if not match or not 1 <= int(match.group(2)) <= 65535 or ".." in match.group(1):
            raise ValueError("Network destinations must be exact host:port strings (no wildcards).")
        rule = canonical(value)
        host = rule.rsplit(":", 1)[0]
        last = host.rsplit(".", 1)[-1]
        if last.isdigit() or last.startswith("0x"):
            try:
                public = ipaddress.ip_address(host).is_global
            except ValueError:
                public = False
        else:
            public = "." in host and not host.endswith(PRIVATE_SUFFIXES)
        if not public:
            raise ValueError(f"Egress to a loopback, private or local name is not allowed: {rule}")
        rules.append(rule)
    return list(dict.fromkeys(rules))

def block_rules(values):
    """Hosts to deny: exact or "*.domain", with an optional port."""
    if not isinstance(values, list) or len(values) > 50:
        raise ValueError("Provide at most 50 blocked hosts.")
    for value in values:
        if not isinstance(value, str) or not re.fullmatch(r"(\*\.)?[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}(:\d{1,5})?", value):
            raise ValueError("Blocked hosts must look like host, host:port or *.domain.")
        if ":" in value and not 1 <= int(value.rsplit(":", 1)[1]) <= 65535:
            raise ValueError("Blocked ports are from 1 to 65535.")
    return list(dict.fromkeys(canonical(value) for value in values))

def inside(path, parent):
    """samefile, not string comparison: macOS ignores case and has several names for one folder."""
    return os.path.exists(parent) and any(os.path.exists(p) and os.path.samefile(p, parent) for p in (path, *path.parents))

def resolve_command(command):
    """A server command as run here. "./x" is relative to the data folder, "python3" is the Python running
    the lab, and another bare program name is found on PATH."""
    local = lambda item: str(paths.HOME / item[2:]) if item.startswith("./") else item
    program = command[0]
    if program == "python3":
        program = sys.executable
    elif "/" not in program:
        program = shutil.which(program) or program
    return [local(program), *map(local, command[1:])]

# Where a path may start and end inside an argument: "--directory=/x", "-C/x", "/x:/app:ro", "cd /x && python3 s.py".
PATH_START = re.compile(r"""(?:^|(?<=[\s=:,;'"()<>|&`])|(?<=^-[A-Za-z]))(?:file://)?(?=~/|\$HOME/|\$\{HOME\}/|/[^/\s])""")
PATH_END = re.compile(r"""[\s=:,;'"()<>|&`]|$""")

def named_paths(argument):
    """The existing paths an argument names, alone or among other text; for each start, the longest that exists."""
    if Path(argument).is_absolute() and os.path.exists(argument):
        return [Path(argument)]
    found = []
    for start in PATH_START.finditer(argument):
        rest = re.sub(r"^(~|\$HOME|\$\{HOME\})(?=/)", lambda _: str(Path.home()), argument[start.end():])
        ends = [end.start() for end in PATH_END.finditer(rest) if end.start()]
        for text in (rest[:end].replace("\\ ", " ") for end in reversed(ends)):
            if os.path.exists(text):
                found.append(Path(text))
                break
    return found

def server_paths(servers):
    """Code and data of gateway servers, which run on the host: no sandbox may write there."""
    home = Path.home()
    paths = []
    for server in servers.values():
        for argument in resolve_command(server["command"]) if "command" in server else []:
            for named in named_paths(argument):
                # A link counts where it is and where it leads: a virtual environment's python is one.
                for path in dict.fromkeys((named.parent.resolve() / named.name, named.resolve())):
                    if path.is_file() and path.parent != home:
                        path = path.parent
                    if path not in paths:
                        paths.append(path)
    return paths

def check_clonable(path, text):
    """`sbx` clones a Git repository from its top folder only, and only when `.git` there is a folder."""
    top = next((parent for parent in (path, *path.parents) if (parent / ".git").exists()), None)
    if top is None:
        raise ValueError(f"A clone needs a Git repository: {text} is not in one.")
    if not (top / ".git").is_dir():
        raise ValueError(f"A clone cannot be made of {text}: it is in a Git worktree, a submodule or a repository "
                         "with a separate Git folder. Use an ordinary checkout.")
    if top != path:
        raise ValueError(f"A clone is made of a whole repository: use its top folder, {top}, instead of {text}.")

def shared_folder(entry, servers):
    """Check one "/abs/path:ro|rw" entry and return (resolved path, access)."""
    if not isinstance(entry, str) or entry.count(":") != 1 or not entry.endswith((":ro", ":rw", ":clone")):
        raise ValueError('Shared folders look like "/absolute/path:ro", ":rw" or ":clone".')
    text, access = entry.split(":")
    if not text.startswith("/") or not os.path.isdir(text):
        raise ValueError(f"Shared folder is not an existing absolute directory: {text}")
    path, home = Path(text).resolve(), Path.home().resolve()
    refuse = f"This folder may not be shared: {text}"
    if inside(home, path) or any(inside(path, Path(tree)) for tree in SYSTEM_TREES):
        raise ValueError(refuse + " (it is your home folder, above it, or a system folder).")
    temporary = Path(tempfile.gettempdir())
    if any(os.path.exists(parent) and os.path.samefile(path, parent) for parent in (*SHARED_PARENTS, temporary)):
        raise ValueError(refuse + " (it holds other programs' temporary files or volumes; share a folder inside it).")
    for depth, parent in enumerate((path, *path.parents)):
        if os.path.samefile(parent, home):
            inner = path.parts[len(path.parts) - depth:]
            if (any(part.startswith(".") for part in inner)
                    or (sys.platform == "darwin" and inner[0].lower() == "library")):
                raise ValueError(refuse + " (hidden folders and ~/Library hold credentials).")
    if access == "clone":
        check_clonable(path, text)
    # The lab's code and data, the Python that runs it, and server code all run or are trusted on your computer.
    for protected in (paths.code(), paths.HOME, Path(sys.prefix), *server_paths(servers)):
        if inside(path, protected) or inside(protected, path):
            raise ValueError(refuse + " (it overlaps the lab, its Python or a gateway server).")
    return str(path), access

def check_overlaps(folders, where):
    """An agent has root in its sandbox: it can rename the writable folder above a read-only one and put its own in
    its place, so that one protects nothing. A clone's repository may not be shared a second way either. A writable
    folder inside a read-only one is fine."""
    for index, (path, access) in enumerate(folders):
        for other_index, (other, other_access) in enumerate(folders):
            if index == other_index or not inside(Path(path), Path(other)):
                continue
            if "clone" in (access, other_access) or (access, other_access) == ("ro", "rw"):
                raise ValueError(f"{where}: {path}:{access} and {other}:{other_access} overlap. A read-only folder "
                                 "inside a writable one is not protected, and a clone may not overlap another folder.")

def validate_sandbox(agent, box, servers):
    where = f"sandboxes.{agent}"
    _exact(box, SANDBOX_FIELDS, where)
    services = box["host_services"]
    if services not in ([], [MODEL_SERVICE]):
        raise ValueError(f'{where}.host_services must be [] or ["{MODEL_SERVICE}"], the model service.')
    _choice(box["engine"], "engine", f"{where}.engine")
    model = box["model"]
    builtin = box["engine"] == "builtin"
    if (agent in OWN_ACCOUNT_AGENTS and not builtin) or (builtin and agent not in (*OWN_ACCOUNT_AGENTS,
                                                                                *OWN_MODEL_AGENTS)):
        raise ValueError(f"{where}.engine must be builtin for {', '.join(OWN_ACCOUNT_AGENTS)}; only they and "
                         f"{', '.join(OWN_MODEL_AGENTS)} can be.")
    if builtin:
        if model is not None or services:
            raise ValueError(f"{where}: with engine builtin, {agent} chooses its own model, so model is null and "
                             "host_services is [].")
    elif model is None:
        if box["engine"] not in MODEL_AGENTS[agent]:
            raise ValueError(f"{where}.model is required for engine {box['engine']}.")
    elif not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model):
        raise ValueError(f"{where}.model must be null or a model identifier.")
    _integer(box["cpus"], 1, 16, f"{where}.cpus")
    _integer(box["memory_mb"], 512, 32768, f"{where}.memory_mb")
    _integer(box["context_tokens"], 2048, 131072, f"{where}.context_tokens")
    allowed = egress_rules(box["egress"])
    _choice(box["kit_hosts"], "kit_hosts", f"{where}.kit_hosts")
    if box["engine"] == "gateway" and not services:
        raise ValueError(f"{where}: the LLM gateway is reached through {MODEL_SERVICE}; list it in host_services.")
    for rule in block_rules(box["block"]):
        if services and rule in (MODEL_SERVICE, "localhost"):
            raise ValueError(f"{where}: {rule} is both listed in host_services and blocked.")
        if rule in allowed or any(a.rsplit(":", 1)[0] == rule for a in allowed):
            raise ValueError(f"{where}: {rule} is both allowed and blocked.")
    if not isinstance(box["folders"], list) or len(box["folders"]) > 8:
        raise ValueError(f"{where}.folders must list at most 8 folders.")
    check_overlaps([shared_folder(entry, servers) for entry in box["folders"]], f"{where}.folders")
    clones = [entry for entry in box["folders"] if entry.endswith(":clone")]
    if len(clones) > 1 or (clones and box["folders"][0] != clones[0]):
        raise ValueError(f"{where}.folders: at most one folder may be a :clone, and it must come first.")
    listed = box["servers"]
    if listed is not None and not (isinstance(listed, list) and len(listed) <= 16
                                   and all(isinstance(n, str) and re.fullmatch(SERVER_NAME, n) for n in listed)):
        raise ValueError(f"{where}.servers must be null (every tool server) or a list of server names.")
    folder = box["skills"]
    if folder is not None and not (isinstance(folder, str) and len(folder) <= 1024 and folder.isprintable()
                                   and folder.startswith(("/", "~/"))):
        raise ValueError(f'{where}.skills must be null or the folder that holds your skills, such as "~/my-skills".')
    image = box["image"]
    if image is not None and not (isinstance(image, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}", image)):
        raise ValueError(f"{where}.image must be null or an image reference such as myteam/tools:1.")
    ports = box["ports"]
    if (not isinstance(ports, list) or len(ports) > 8
            or any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
            or len(set(ports)) != len(ports)):
        raise ValueError(f"{where}.ports must list at most 8 different ports from 1024 to 65535.")

def validate_url(url, where):
    """https, or plain http to this machine. A key goes in secrets/, never in the URL."""
    parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    local = parts and parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")
    if not parts or not parts.hostname or not (parts.scheme == "https" or local) or "@" in parts.netloc or parts.fragment:
        raise ValueError(f"{where} must be an https URL (or http on this machine) without credentials.")

def validate_servers(servers):
    if not isinstance(servers, dict) or len(servers) > 16:
        raise ValueError("servers must be an object with at most 16 entries.")
    for name, server in servers.items():
        if not re.fullmatch(SERVER_NAME, name):
            raise ValueError("Server names use lowercase letters, digits and hyphens.")
        optional = {"opt_in"} if isinstance(server, dict) and "opt_in" in server else set()
        if optional and type(server["opt_in"]) is not bool:
            raise ValueError(f"servers.{name}.opt_in must be true or false.")
        if isinstance(server, dict) and "url" in server:
            _exact(server, {"url", *optional}, f"servers.{name}")
            validate_url(server["url"], f"servers.{name}.url")
            continue
        _exact(server, {"command", *optional}, f"servers.{name}")
        command = server["command"]
        if (not isinstance(command, list) or not command or len(command) > 32
                or any(not isinstance(item, str) for item in command)
                or ("/" in command[0] and not command[0].startswith(("/", "./")))):
            raise ValueError(f"servers.{name}.command must be a list starting with a program name, "
                             "an absolute path or a ./ path.")

def offered(servers, listed):
    """The tool servers a sandbox gets: those its `servers` names, or without that list, all but the opt-in ones."""
    return {name: server for name, server in servers.items()
            if (name in listed if listed is not None else not server.get("opt_in"))}

def validate_policy(policy, servers=None):
    """`servers` None: a stored policy, whose gateway tool names were checked when it was applied."""
    _exact(policy, {"version", "tools", "approval_ttl_seconds", "agents"}, "policy")
    if type(policy["version"]) is not int or policy["version"] != POLICY_VERSION:
        raise ValueError(f"Expected policy version {POLICY_VERSION}.")
    tools = policy["tools"]
    if not isinstance(tools, dict) or not set(BUILTIN_TOOLS) <= set(tools) or len(tools) > 200:
        raise ValueError(f"policy.tools must define {', '.join(BUILTIN_TOOLS)}.")
    for name, mode in tools.items():
        if name not in BUILTIN_TOOLS:
            if not re.fullmatch(EXTERNAL_TOOL, name) or (servers is not None and name.split("__")[0] not in servers):
                raise ValueError(f"policy.tools.{name}: expected <server>__<tool> for a server in lab.json.")
        _choice(mode, name if name in BUILTIN_TOOLS else "tool_mode", f"policy.tools.{name}")
    # A subset is accepted: a stored policy may predate an agent.
    if not isinstance(policy["agents"], dict) or not set(policy["agents"]) <= set(AGENTS):
        raise ValueError(f"policy.agents may only name {', '.join(AGENTS)}.")
    for agent, overrides in policy["agents"].items():
        where = f"policy.agents.{agent}"
        _exact(overrides, MODES, where)
        seen = set()
        for mode, names in overrides.items():
            if not isinstance(names, list):
                raise ValueError(f"{where}.{mode} must be a list of tool names.")
            for name in names:
                if not isinstance(name, str) or name not in tools or name in seen:
                    raise ValueError(f"{where}: each override names one tool from policy.tools, once.")
                if name in BUILTIN_TOOLS and mode == "approval":
                    raise ValueError(f"{where}: {name} supports allow or deny.")
                seen.add(name)
    _integer(policy["approval_ttl_seconds"], 10, 3600, "policy.approval_ttl_seconds")
    return policy

def panel_titles():
    return [panel["title"] for panel in json.loads(DASHBOARD.read_text(encoding="utf-8"))["panels"]]

def validate_grafana(grafana):
    _exact(grafana, {"enabled", "port", "refresh", "time_range", "retention_days", "hidden_panels", "alerts"}, "grafana")
    _boolean(grafana["enabled"], "grafana.enabled")
    _integer(grafana["port"], 1024, 65535, "grafana.port")
    _integer(grafana["retention_days"], 1, 90, "grafana.retention_days")
    _choice(grafana["refresh"], "refresh", "grafana.refresh")
    _choice(grafana["time_range"], "time_range", "grafana.time_range")
    titles = panel_titles()
    if not isinstance(grafana["hidden_panels"], list) or any(item not in titles for item in grafana["hidden_panels"]):
        raise ValueError(f"grafana.hidden_panels may only list: {', '.join(titles)}.")
    alerts = grafana["alerts"]
    _exact(alerts, {"approval_age_fraction", "denied_calls", "window_minutes"}, "grafana.alerts")
    fraction = alerts["approval_age_fraction"]
    if type(fraction) not in (int, float) or not 0.1 <= fraction <= 0.95:
        raise ValueError("grafana.alerts.approval_age_fraction must be from 0.1 to 0.95.")
    _integer(alerts["denied_calls"], 0, 1000, "grafana.alerts.denied_calls")
    _integer(alerts["window_minutes"], 1, 60, "grafana.alerts.window_minutes")

def validate_gateway(gateway):
    """A company LLM gateway. It is reached from your computer, so a private address is fine."""
    if gateway is None:
        return
    _exact(gateway, {"url", "wire", "model"}, "gateway")
    url = gateway["url"]
    parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    if not parts or parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or parts.query or parts.fragment:
        raise ValueError("gateway.url must be an https base URL without credentials or query, such as https://host/v1.")
    _choice(gateway["wire"], "wire", "gateway.wire")
    if not isinstance(gateway["model"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", gateway["model"]):
        raise ValueError("gateway.model must be a model identifier.")

def validate(document):
    _exact(document, {"version", "sandboxes", "policy", "grafana", "servers", "gateway"}, "lab.json")
    if type(document["version"]) is not int or document["version"] != 3:
        raise ValueError("Expected lab.json version 3.")
    validate_servers(document["servers"])
    _exact(document["sandboxes"], AGENTS, "sandboxes")
    for agent, box in document["sandboxes"].items():
        validate_sandbox(agent, box, document["servers"])
        if box["engine"] == "gateway" and document["gateway"] is None:
            raise ValueError(f"sandboxes.{agent}.engine is gateway, but lab.json has no gateway.")
    validate_gateway(document["gateway"])
    validate_policy(document["policy"], document["servers"])
    validate_grafana(document["grafana"])
    return document

def _objects(value, where):
    if not isinstance(value, dict) or any(not isinstance(item, dict) for item in value.values()):
        raise ValueError(f"{where} must be an object of objects.")
    return value

def agent_defaults(agent, defaults):
    """What `defaults` means for one agent: those with their own account take no model settings from it."""
    if agent not in OWN_ACCOUNT_AGENTS:
        return dict(defaults)
    return {**defaults, "engine": "builtin", "model": None, "host_services": [], "kit_hosts": OWN_ACCOUNT_AGENTS[agent]}

def expand(document):
    """The file form, where each sandbox lists only what differs from `defaults`, to the full form the code uses.
    Version 2 files are already full."""
    if not isinstance(document, dict):
        return document
    document = dict(document)
    if document.get("version") == 2:
        document["version"] = 3
    if "defaults" in document:
        defaults = document.pop("defaults")
        if not isinstance(defaults, dict):
            raise ValueError("defaults must be an object.")
        given = _objects(document.get("sandboxes", {}), "sandboxes")
        defaults = {**OPTIONAL_FIELDS, **defaults}
        document["sandboxes"] = {**given, **{agent: {**agent_defaults(agent, defaults), **given.get(agent, {})}
                                             for agent in AGENTS}}
    else:
        given = document.get("sandboxes")
        if isinstance(given, dict) and isinstance(given.get("claude"), dict):  # written before the newer agents
            document["sandboxes"] = {**{agent: agent_defaults(agent, given["claude"]) for agent in OWN_ACCOUNT_AGENTS},
                                     **given}
    boxes = document.get("sandboxes")
    if isinstance(boxes, dict):  # files written before these fields existed
        document["sandboxes"] = {agent: {**copy.deepcopy(OPTIONAL_FIELDS), **box} if isinstance(box, dict) else box
                                 for agent, box in boxes.items()}
    policy = document.get("policy")
    if isinstance(policy, dict):
        given = _objects(policy.get("agents", {}), "policy.agents")
        empty = {agent: {**{mode: [] for mode in MODES}, **given.get(agent, {})} for agent in AGENTS}
        document["policy"] = {**policy, "agents": {**given, **empty}}
    return document

def compact(document):
    """The reverse of expand: the most common value of each sandbox field becomes its default."""
    boxes = document["sandboxes"]
    values = {key: [json.dumps(boxes[agent][key]) for agent in MODEL_AGENTS] for key in SANDBOX_FIELDS}
    full = {key: json.loads(max(found, key=found.count)) for key, found in values.items()}
    differences = {agent: {key: value for key, value in boxes[agent].items()
                           if value != agent_defaults(agent, full)[key]} for agent in AGENTS}
    defaults = {key: value for key, value in full.items() if key not in OPTIONAL_FIELDS or value != OPTIONAL_FIELDS[key]}
    agents = {agent: {mode: names for mode, names in modes.items() if names}
              for agent, modes in document["policy"]["agents"].items()}
    policy = {key: value for key, value in document["policy"].items() if key != "agents"}
    if any(agents.values()):
        policy["agents"] = {agent: modes for agent, modes in agents.items() if modes}
    return {"version": 3, "defaults": defaults,
            "sandboxes": {agent: change for agent, change in differences.items() if change or agent in MODEL_AGENTS},
            "policy": policy, **{key: document[key] for key in ("grafana", "gateway", "servers")}}

def load(path=None):
    return validate(expand(json.loads(Path(path or PATH).read_text(encoding="utf-8"))))

def upgrade():
    """Rewrite a version 2 file in the short form, keeping a copy."""
    if json.loads(PATH.read_text(encoding="utf-8")).get("version") != 2:
        return
    document = load()
    shutil.copyfile(PATH, PATH.with_name(PATH.name + ".v2"))
    save(document)
    print(f"Rewrote {PATH} in the shorter version 3 form. The old file is {PATH.name}.v2.")

# --- per-project settings ---------------------------------------------------

def project_file(project):
    """Kept in your data folder, never in the project: the agent can write there."""
    name = re.sub(r"[^A-Za-z0-9._-]", "-", Path(project).name)[:40] or "root"
    return paths.HOME / "projects" / f"{name}-{hashlib.sha256(str(project).encode()).hexdigest()[:8]}.json"

def project_overrides(project, agent):
    """Sandbox fields this project changes, for one agent."""
    path = project_file(project)
    if not path.exists():
        return {}
    return overrides_in(json.loads(path.read_text(encoding="utf-8")), agent, path)

def overrides_in(document, agent, where="project settings"):
    """The sandbox fields a project document changes for one agent."""
    if not isinstance(document, dict) or not set(document) <= {"project", "defaults", "sandboxes"}:
        raise ValueError(f"{where} may only contain project, defaults and sandboxes.")
    boxes = _objects(document.get("sandboxes", {}), f"{where}: sandboxes")
    defaults = document.get("defaults", {})
    if not isinstance(defaults, dict) or not set(boxes) <= set(AGENTS):
        raise ValueError(f"{where}: defaults must be an object, and sandboxes may only name {', '.join(AGENTS)}.")
    overrides = {**defaults, **boxes.get(agent, {})}
    if not set(overrides) <= set(SANDBOX_FIELDS):
        raise ValueError(f"{where}: sandbox settings are {', '.join(SANDBOX_FIELDS)}.")
    return overrides

def load_project(project):
    """This folder's project settings, or an empty document."""
    path = project_file(project)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"project": str(project), "defaults": {}, "sandboxes": {}}

def save_project(project, document):
    path = project_file(project)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths.write_atomic(path, json.dumps(document, indent=2) + "\n")
    return path

def revision(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()[:12]

def save(document):
    validate(document)
    paths.write_atomic(PATH, json.dumps(compact(document), indent=2) + "\n")

def leaves(document, prefix=""):
    """Dotted paths of every setting. Lists count as one value."""
    result = {}
    for key, value in document.items():
        path = prefix + key
        if isinstance(value, dict):
            result.update(leaves(value, path + "."))
        elif key != "version":
            result[path] = value
    return result

def sensitive(path):
    """Settings that change what an agent can reach or do."""
    return path.startswith(("policy.", "servers.", "gateway")) or path.endswith((".egress", ".folders", ".block", ".kit_hosts", ".host_services", ".image", ".ports", ".servers", ".skills"))

def leaves_computer(path, value):
    """Would this value of an engine or a model send what the agent reads to someone else?"""
    if path.endswith(".engine"):
        return value not in (None, *LOCAL_ENGINES)
    return path.endswith(".model") and isinstance(value, str) and value.endswith((":cloud", "-cloud"))

def diff(old, new):
    before, after = leaves(old), leaves(new)
    return [{"path": path, "old": before.get(path), "new": after.get(path),
             "sensitive": sensitive(path) or leaves_computer(path, after.get(path)),
             "leaves": leaves_computer(path, after.get(path))}
            for path in {**before, **after} if json.dumps(before.get(path)) != json.dumps(after.get(path))]
