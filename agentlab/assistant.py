"""LLM proposals for lab.json. Output is untrusted data: allowlisted paths, full validation, no writes."""
import copy
import json
import subprocess
import tempfile
import urllib.error
import urllib.request

from agentlab import sandboxes
from agentlab import settings

BACKENDS = ("local", "claude")
MAX_CHANGES = 40
SYSTEM = """You edit the configuration of a local agent sandbox lab.
Answer with ONE JSON object and nothing else: {"changes":[{"path":"<dotted path>","value":<new value>}]}
Use only paths that appear in "settings". Change only what the request asks for. Return {"changes":[]} if nothing applies.
Keep each value's JSON type. Meaning of the settings:
- sandboxes.<agent>: engine (llamacpp, ollama, openai, anthropic; builtin and unchangeable for shell, copilot and
  cursor), model (null only for openai/anthropic/builtin),
  cpus 1-16, memory_mb 512-32768, context_tokens 2048-131072, egress (list of exact public "host:port" strings),
  kit_hosts (keep or block the hosts built into the agent), host_services (["localhost:17434"] lets the agent use the
  local model, [] blocks it), block (list of hosts to deny, "host" or "*.domain").
- policy.tools.*: allow, approval or deny (the three read tools: allow or deny only).
- policy.agents.<agent>.{allow,approval,deny}: tool names that override policy.tools for that agent. A tool appears
  in at most one of an agent's three lists. policy.approval_ttl_seconds: how long a request waits.
- grafana: port, refresh (5s,10s,30s,1m), time_range (15m,1h,6h,24h,7d), retention_days,
  hidden_panels (list of titles from "panel_titles"), alerts.approval_age_fraction 0.1-0.95,
  alerts.denied_calls, alerts.window_minutes.
Never widen network access or permissions unless the request explicitly asks for it."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["changes"], "properties": {"changes": {
    "type": "array", "maxItems": MAX_CHANGES, "items": {"type": "object", "additionalProperties": False,
    "required": ["path", "value"], "properties": {"path": {"type": "string"}, "value": {}}}}}}

def parse(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("The assistant did not return JSON.")
    return json.loads(text[start:end + 1])

def post_local(url, payload):
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with sandboxes.local_opener().open(request, timeout=60) as response:
            raw = response.read(2_000_001)
    except urllib.error.HTTPError as error:
        raise ValueError(f"The local model returned HTTP {error.code}.") from None
    except (urllib.error.URLError, TimeoutError):
        raise ValueError("The local model did not answer.") from None
    if len(raw) > 2_000_000:
        raise ValueError("Model response exceeded limit.")
    return json.loads(raw)

def ask_local(payload):
    models = sandboxes.get_models("llamacpp")
    if not models:
        raise ValueError("No local model answered. Start llama.cpp or choose Claude.")
    response = post_local(sandboxes.ENDPOINTS["llamacpp"] + "/chat/completions", {
        "model": models[0], "temperature": 0, "max_tokens": 4000, "stream": False,
        "response_format": {"type": "json_object"}, "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": payload}]})
    return parse(response["choices"][0]["message"]["content"])

def ask_claude(payload):
    # No tools, no MCP, no customizations, empty working directory: text in, JSON out.
    command = [sandboxes.executable("claude"), "-p", "--tools", "", "--strict-mcp-config", "--safe-mode",
               "--no-session-persistence", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
               "--system-prompt", SYSTEM]
    with tempfile.TemporaryDirectory() as empty:
        try:
            result = subprocess.run(command, input=payload, cwd=empty, env=sandboxes.environment(),
                                    capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            raise ValueError("Claude did not answer in time.") from None
    if result.returncode:
        raise ValueError("Claude Code returned an error. Check that `claude` is logged in.")
    answer = json.loads(result.stdout)
    structured = answer.get("structured_output")
    return structured if structured is not None else parse(answer.get("result") or "")

def editable(document):
    """What the assistant may see and set: never commands or folder paths."""
    return {path: value for path, value in settings.leaves(document).items()
            if not path.startswith(("servers.", "gateway")) and not path.endswith((".folders", ".image", ".ports"))}

def apply_changes(current, answer):
    changes = answer.get("changes") if isinstance(answer, dict) and set(answer) == {"changes"} else None
    if not isinstance(changes, list) or len(changes) > MAX_CHANGES:
        raise ValueError("The assistant returned an unexpected structure.")
    allowed = editable(current)
    proposed = copy.deepcopy(current)
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"path", "value"} or change["path"] not in allowed:
            raise ValueError("The assistant tried to change an unknown setting.")
        *parents, key = change["path"].split(".")
        target = proposed
        for part in parents:
            target = target[part]
        target[key] = change["value"]
    return settings.validate(proposed)

def propose(request, current, backend="local"):
    if not isinstance(request, str) or not 1 <= len(request) <= 4000:
        raise ValueError("Write a request of 1–4000 characters.")
    if backend not in BACKENDS:
        raise ValueError("Unknown assistant backend.")
    payload = json.dumps({"request": request, "settings": editable(current),
                          "panel_titles": settings.panel_titles(), "host_facts": sandboxes.discover()})
    try:
        answer = ask_local(payload) if backend == "local" else ask_claude(payload)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise ValueError("The assistant did not return usable JSON. Nothing was changed.") from None
    proposed = apply_changes(current, answer)
    return {"config": proposed, "changes": settings.diff(current, proposed)}
