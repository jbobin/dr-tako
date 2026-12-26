"""LLM proposals for lab.json. Output is untrusted data: allowlisted paths, full validation, no writes."""
import copy
import json
import subprocess
import tempfile
import urllib.error
import urllib.request

from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import settings

BACKENDS = ("local", "claude")
MAX_CHANGES = 40
SYSTEM = """You edit the configuration of a local agent sandbox lab.
Answer with ONE JSON object and nothing else: {"changes":[{"path":"<dotted path>","value":<new value>}]}
Use only paths that appear in "settings". Change only what the request asks for. Return {"changes":[]} if nothing applies.
Keep each value's JSON type. Meaning of the settings:
- sandboxes.<agent>: engine (llamacpp, ollama, openai, anthropic; builtin and unchangeable for shell, copilot and
  cursor; opencode may be builtin too: its own models and providers, which needs kit_hosts keep and host_services []),
  model (null only for openai/anthropic/builtin),
  cpus 1-16, memory_mb 512-32768, context_tokens 2048-131072, egress (list of exact public "host:port" strings),
  kit_hosts (keep or block the hosts built into the agent), host_services (["localhost:17434"] lets the agent use the
  local model, [] blocks it), servers (null for every tool server, or the list of those the sandbox may use), block (list of hosts to deny, "host" or "*.domain").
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

def local_model():
    """(engine, model) that answers on this computer: one that lab.json uses if possible. Never one that Ollama runs
    on its own servers: "local" promises that nothing leaves this computer."""
    served = [(engine, model) for engine in settings.LOCAL_ENGINES for model in sandboxes.get_models(engine)
              if not settings.leaves_computer("x.model", model)]
    if not served:
        raise ValueError("No model answered on this computer. Start llama.cpp or Ollama, or choose Claude.")
    used = [(box["engine"], box["model"]) for box in settings.load()["sandboxes"].values()]
    return next((choice for choice in used if choice in served), served[0])

def ask_local(payload, system=SYSTEM, history=()):
    engine, model = local_model()
    response = post_local(sandboxes.ENDPOINTS[engine] + "/chat/completions", {
        "model": model, "temperature": 0, "max_tokens": 4000, "stream": False,
        "response_format": {"type": "json_object"}, "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "system", "content": system}, *history, {"role": "user", "content": payload}]})
    return parse(response["choices"][0]["message"]["content"])

def ask_claude(payload, system=SYSTEM, schema=SCHEMA):
    # No tools, no MCP, no customizations, empty working directory: text in, JSON out.
    command = [sandboxes.executable("claude"), "-p", "--tools", "", "--strict-mcp-config", "--safe-mode",
               "--no-session-persistence", "--output-format", "json", "--json-schema", json.dumps(schema),
               "--system-prompt", system]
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

def editable(document, access=False):
    """What the assistant may see and set: never commands. Folders, images and ports only with `access`, which
    the conversation uses because it asks you about each of them."""
    hidden = (".skills",) if access else (".folders", ".image", ".ports", ".skills")
    return {path: value for path, value in settings.leaves(document).items()
            if not path.startswith(("servers.", "gateway")) and not path.endswith(hidden)}

def apply_changes(current, answer, access=False):
    changes = answer.get("changes") if isinstance(answer, dict) and set(answer) == {"changes"} else None
    if not isinstance(changes, list) or len(changes) > MAX_CHANGES:
        raise ValueError("The assistant returned an unexpected structure.")
    allowed = editable(current, access)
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

# --- the conversation (`dr-tako config chat`) ------------------------------

MAX_TURNS, MAX_SAY = 20, 4000
PROTOCOL = """
Reply to EVERY message with ONE JSON object and nothing else:
{"say": "<what the user reads: one question, or the summary of what you propose>", "changes": null, "done": false}
While you interview, "changes" is null and "done" false. When the user agrees with your summary, reply once with
"done": true and "changes": [{"path": "<dotted path from settings>", "value": <new value>}]. Use only paths that
exist in "settings" (or the allowed project paths named in "scope"). The lab validates everything you return and
asks the user about each change.
If nothing needs to change (the request is refused, or it needs only a command-line flag), end at once with
"done": true and "changes": [] and say why in "say". Do not keep chatting."""
CHAT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["say", "changes", "done"], "properties": {
    "say": {"type": "string"}, "done": {"type": "boolean"},
    "changes": {"anyOf": [{"type": "null"}, SCHEMA["properties"]["changes"]]}}}

def briefing():
    return (paths.PACKAGE / "briefing.md").read_text(encoding="utf-8")

def check_turn(answer):
    """One reply of the model, or ValueError saying what was wrong with it."""
    if not isinstance(answer, dict) or set(answer) - {"say", "changes", "done"} or "say" not in answer:
        raise ValueError('Reply with one JSON object with "say", "changes" and "done".')
    say, changes, done = answer["say"], answer.get("changes"), answer.get("done", False)
    if not isinstance(say, str) or not say.strip() or len(say) > MAX_SAY or not isinstance(done, bool):
        raise ValueError('"say" must be a short text and "done" true or false.')
    if changes is not None and (not isinstance(changes, list) or len(changes) > MAX_CHANGES):
        raise ValueError('"changes" must be null or a list of {"path","value"}.')
    if done and not changes:
        return {"say": say, "changes": None, "done": True}
    return {"say": say, "changes": changes if done else None, "done": done}

def user_content(history, message, context):
    """What the user's turn sends: the lab's facts go in the first message only."""
    return json.dumps({"message": message} if history else {"context": context, "message": message})

def chat_turn(history, message, context, backend="local"):
    """Send the conversation so far plus the user's message; returns the checked reply. `context` is lab-made facts."""
    if backend not in BACKENDS:
        raise ValueError("Unknown assistant backend.")
    system = briefing() + "\n" + PROTOCOL
    payload = user_content(history, message, context)
    try:
        if backend == "local":
            answer = ask_local(payload, system, history)
        else:  # claude -p keeps nothing: the conversation is replayed in the prompt
            replay = json.dumps({"conversation": list(history), "now": json.loads(payload)})
            answer = ask_claude(replay, system, CHAT_SCHEMA)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise ValueError("The assistant did not return usable JSON.") from None
    return check_turn(answer)
