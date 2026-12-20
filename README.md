# Agent Lab

Coding agents (Claude Code, Codex, OpenCode, Copilot, Cursor) or a plain shell in Docker Sandboxes, Grafana for supervision, configured by `lab.json`. The agents get supervised MCP tools from any MCP server you plug into the gateway.

```sh
pip install .            # once, from the source folder: adds the `agentlab` command
agentlab doctor          # check what is missing and how to fix it
cd ~/code/my-project
agentlab run             # OpenCode, working on this folder; or: run claude, codex, copilot, cursor, shell
agentlab stop            # from another terminal: stop it and write the session log
```

**`run` shares the folder you are in with the agent, read and write**, at the same path, and the agent starts there. Add `--ro` to share it read only, or `--no-folder` to share nothing. System folders, your home folder, hidden folders and the lab's own folders are refused. Treat what the agent changed as untrusted until you have reviewed it. Each folder gets its own sandbox.

`run` opens Grafana in your browser and an agent Terminal, then stays open to ask for approvals (Ctrl+C there closes only the approvals view). It also accepts `--no-terminals` and `--no-browser`. The first run asks which model to use; `agentlab setup` asks again. Your settings and data are in `~/.agentlab/` (set `AGENTLAB_HOME` for another place): `lab.json` below means the file there. `agentlab --help` lists every command. Full reference: [DOCUMENTATION.md](docs/DOCUMENTATION.md).

## Agents

| `agentlab run …` | Model |
|---|---|
| `opencode` (default), `claude`, `codex` | the one in `lab.json`: local, your account or a gateway |
| `copilot`, `cursor` | their own account only; sign in inside the agent, or with `sbx secret set github` / `sbx secret set cursor` |
| `shell` | none: a sandbox to run your own commands or tools in |

All of them get the lab's supervised tools. Copilot and Cursor keep their kit's internet hosts (they cannot work without them); `shell` keeps none. Sign-in for Copilot and Cursor has not been tried.

## Several projects at once

Run `agentlab run` in each project folder. Grafana is shared and has a **Sandbox** selector; each `run` terminal asks about its own sandbox only, and `agentlab approve` about all of them.

```sh
agentlab status          # which sessions are running
agentlab stop            # the only session, or else the one(s) of the folder you are in
agentlab stop --all      # everything
```

The same agent with the same settings can run only once. A change to `policy` in `lab.json` takes effect at the next start and cancels the requests waiting in every session.

## Use your own account or gateway

`lab.json` uses your local model. Two flags change that for one session:

```sh
agentlab run claude --model anthropic              # Anthropic; only its API and sign-in hosts are opened
agentlab run codex  --model openai                 # OpenAI, likewise
agentlab run claude --model gateway                # your company's LLM gateway
agentlab run codex  --model openai --network all   # also the agent kit's other hosts (GitHub and others)
```

`--model local|anthropic|openai|gateway`: Claude can use `anthropic`, Codex `openai`, OpenCode either. `--network provider|all` sets `kit_hosts` to `block` or `keep`; without it, `lab.json` applies.

Set up your credential once. The lab never reads it.

| You have | Do this |
|---|---|
| Anthropic API key | `sbx secret set anthropic` |
| Claude Pro or Max account | nothing; type `/login` inside Claude Code |
| OpenAI API key | `sbx secret set openai` |
| ChatGPT account | `sbx secret set openai --oauth` |
| Gateway key | fill `gateway` in `lab.json`, then `sbx secret set agentlab-gateway` |

```json
"gateway": {"url": "https://llm.example.com/v1", "wire": "openai", "model": "your-model"}
```

`wire` is the API the gateway speaks, `openai` or `anthropic`; `url` is its base address, without `/chat/completions` or `/messages`.

- With a hosted or gateway model, your prompts and whatever the agent reads leave your Mac, and may be billed.
- Each choice gets its own sandbox, kept and reused. Work is not shared between them.
- A stored key stays on your Mac; `sbx` adds it to requests outside the sandbox. With `/login`, expect the token to be kept inside the sandbox (not confirmed).
- A gateway is reached from your Mac, so its sandbox needs no internet. Docker warns that its model service can forward the gateway key to other endpoints it supports.
- **Not verified:** that the hosts opened are enough to sign in, and the gateway option against a real gateway. A refused host shows in Grafana; add it to `egress`.

## Requirements

- Python 3.10+, Docker with Compose, and [Docker Sandboxes](https://docs.docker.com/sandboxes-cli/install/) (`sbx`, logged in).
- llama.cpp on `127.0.0.1:8080` or Ollama on `127.0.0.1:11434`, serving the configured model.
- SSH forwarding off: `sbx settings set ssh.agentForwardingEnabled false && sbx daemon restart`.

`agentlab run` turns on sbx model routing (host-wide `feature.model`, `model.server.enabled` and a `model.providers` entry) and restarts the sbx daemon if no sandbox is active.

**First attach:** sbx asks whether each new sandbox may reach `localhost:17434`, its model service. Review and answer in that agent's terminal. Changing a sandbox's settings creates a new sandbox, which asks again.

Then try the example server: *"Search OpenAlex for papers on sparse blind source separation."* The call waits for your answer in the **`agentlab run` terminal**, and Grafana shows it waiting. Answer `y` within 45 seconds and the agent gets the result directly. After that, it gets a request id; tell it to call `request_status` if it does not do so itself.

## Examples

Each example says what to change and what to run. `lab.json` gives every agent the settings in `defaults`; an entry under `sandboxes` lists only what differs for one agent. In the snippets, change only the fields shown. A changed `sandboxes` field takes effect at the next start, in a new sandbox.

### 1. Search papers with a local model, with no internet in the sandbox

This is `lab.json` as shipped.

```sh
agentlab run
```

In the OpenCode window, ask: *"Use openalex__search_works to find papers on sparse blind source separation."* The `agentlab run` terminal then shows:

```
opencode asks for openalex__search_works  (id 883d76046a6459f2, expires in 299s)
{
  "query": "sparse blind source separation"
}
This call runs on your Mac.
Approve? [y = approve, n = deny, Enter = skip]
```

Answer `y` and the result comes back to the agent. If you answer after 45 seconds, tell it: *"Call request_status with that id."* From another terminal, `agentlab stop` ends the session.

### 2. Use Claude Code with your Claude account

```sh
agentlab run claude --model anthropic
```

In the Claude Code window, type `/login` and follow it. To use an API key instead, run `sbx secret set anthropic` once before starting.

### 3. Use Codex with an OpenAI API key or ChatGPT account

```sh
sbx secret set openai   # API key; or: sbx secret set openai --oauth
agentlab stop           # if a session is running
agentlab run codex --model openai
```

### 4. Review a project without letting the agent change it

Share the project read only, with a second folder for what it writes:

Under `sandboxes`:

```json
"opencode": {"folders": ["/Users/you/results:rw"]}
```

```sh
mkdir -p /Users/you/results
cd /Users/you/project
agentlab run --ro
```

Then ask: *"Read /Users/you/project and write a summary to /Users/you/results/summary.md."* Treat what it wrote as untrusted before you run any of it.

### 5. Let the agent install Python packages

Open the two hosts `pip` needs, and nothing else. For one project only, run `agentlab project` in its folder and put this in the file it shows; for all projects, put it in `lab.json`:

```json
"sandboxes": {"opencode": {"egress": ["pypi.org:443", "files.pythonhosted.org:443"]}}
```

Installed packages run inside the sandbox only. Grafana lists both hosts under allowed destinations.

### 6. Give agents different permissions

Let OpenCode read a paper's record without asking, and forbid Codex to search:

```json
"agents": {
  "codex":    {"deny": ["openalex__search_works"]},
  "opencode": {"allow": ["openalex__get_work"]}
}
```

This goes under `policy`. While the lab runs, apply it with `agentlab config apply`.

### 7. Change a setting by asking

```sh
agentlab config ask "Give OpenCode 8 GB of memory and make approvals wait 10 minutes"
```

It prints each change and saves only if you answer `y`.

### 8. Stop an agent's tool calls, then look at what happened

```sh
agentlab halt     # no tool call runs, and waiting requests are cancelled
agentlab status   # recent calls and decisions
agentlab resume
agentlab stop     # prints the path of the session's summary.md
```

`halt` does not stop the sandbox itself; `agentlab stop` does.

## Configuration

Edit `lab.json`, or ask an assistant (local llama.cpp, or Claude through your `claude` login, which sends the request, settings and host facts to Anthropic):

```sh
agentlab config ask "Give Codex 6 GB"   # shows the changes, saves only if you answer y
agentlab config ask "..." --claude
agentlab config apply                   # after editing lab.json by hand, while the lab runs
```

| Section | Contents | Takes effect |
|---|---|---|
| `defaults`, `sandboxes` | engine, model, cpus, memory, context, `egress`, `host_services`, `kit_hosts`, `block`, `folders` | next start |
| `policy` | tool permissions (shared, with per-agent overrides) and how long an approval waits | immediately |
| `servers` | gateway server commands; edited by hand only | next start |
| `grafana` | port, refresh, time range, retention, hidden panels, alert thresholds | immediately (`enabled`: next start) |

Engines `openai`, `anthropic` and `gateway` are covered in [Use your own account or gateway](#use-your-own-account-or-gateway). `gateway` in `lab.json` is edited by hand only.

**Per-project settings:** `agentlab project`, run in a folder, creates a file in `~/.agentlab/projects/` whose `defaults` and `sandboxes` override `lab.json` when you run there. It is deliberately not inside the project, where the agent could edit it to give itself more access. Permissions are not per project.

Grafana is at `http://127.0.0.1:3001`, user `admin`, password in `~/.agentlab/grafana-password`.

## Permissions

`policy.tools` is the shared default. `policy.agents.<agent>` lists tools that agent gets as `allow`, `approval` or `deny` instead. Anything not listed is denied. Start a new tool on `approval`, and move it to `allow` once you trust it. The one built-in tool, `request_status`, reports on a request and collects an approved call.

## Network

- `egress`: extra `host:port` destinations to open.
- `host_services`: what the sandbox may use on your Mac. `["localhost:17434"]` is the model service: listed, the lab never blocks it, and `sbx` still asks you before allowing it; `[]` blocks it, so the agent cannot reach your local model. No other local port can be listed.
- `block`: hosts to deny (`host`, `host:port` or `*.domain`).
- `kit_hosts`: each agent's Docker kit opens many internet hosts (Anthropic, OpenAI, GitHub, OpenRouter and others). This `lab.json` sets `"block"` for all agents, which denies them: an agent reaches its local model and the lab's tools only. Set `"keep"`, or start with `--network all`, to open them again. With a hosted engine, `"block"` leaves that provider's API and sign-in hosts open. Some agent features may stop working with `"block"`; add what you need to `egress`.

## What Grafana shows

The dashboard is about the session's sandbox:

| Panels | Meaning |
|---|---|
| Sandbox, data in and out | Whether it runs, and bytes through its network interface |
| Requests per destination, allowed, blocked | Each `host:port` it contacted or was refused |
| Allowed outbound rules | What it may contact, after blocks; empty means nothing |
| Published ports | Ports on your Mac leading into it; an alert fires if there is one |
| Listening inside | TCP ports open inside the VM, unreachable unless published |
| Shared folders | What it can read, or change |
| Pending decisions, tool calls, alerts | Approvals waiting and calls through the lab's MCP server |

Limits: no request contents or URLs, and no byte count per destination. Bytes and listening ports are read inside the VM, so an agent with root there could falsify them; destinations are recorded on your Mac. Counts run from when the sandbox was created.

## Share a folder

An agent sees the folder you run `agentlab` in, and any folder you list for it. It sees nothing else of yours.

1. To add a folder besides the current one, list it under `sandboxes` in `lab.json` for the agent you start (or under `defaults` for all), with `:ro` (read only) or `:rw` (read and write):
   ```json
   "opencode": {
     "folders": ["/Users/you/project:ro", "/Users/you/results:rw"]
   }
   ```
   Change only `folders` and keep the agent's other fields. The folders must already exist, and `~` is not expanded. Only you can set this; `agentlab config ask` cannot.
2. Restart: `agentlab stop`, then `agentlab run` (or `agentlab run claude`, `codex`). Changed folders mean a **new** sandbox, so `sbx` asks the model question again, and work inside the old one is not carried over.
3. The folder is in the VM under the same path. To check, take the sandbox name from `sbx ls`:
   ```sh
   sbx exec <sandbox> ls /Users/you/project
   sbx exec <sandbox> touch /Users/you/project/test    # must fail for :ro
   ```

**Refused:** `/`, your home folder or above, system folders (`/System`, `/Library`, `/Applications`, `/usr`, `/opt`, `/etc` and the like), the shared temporary folders themselves, hidden folders and `~/Library`, the lab's code and `~/.agentlab/`, the Python that runs it, and gateway server folders.

If every folder is `:ro`, the sandbox also gets an empty scratch folder (`~/.agentlab/run/workspaces/<sandbox>`), because `sbx` needs one writable folder.

**With `:rw`, treat what the agent wrote as untrusted.** A changed script, `Makefile` or git hook runs with your permissions if you run it.

## MCP servers

### Example: OpenAlex

`lab.json` lists one example server that ships with the lab (`agentlab/servers/openalex.py`, written for this lab, not by OpenAlex), which searches research papers. Its two read-only tools, `openalex__search_works` and `openalex__get_work`, are set to `approval`. To drop it, delete its entry under `servers` and its two lines under `policy.tools`.

- **Key (optional):** without one you get a small daily allowance. For more, get a free key from [openalex.org/settings/api-key](https://openalex.org/settings/api-key), then (`read` waits for you to paste it):
  ```sh
  mkdir -p ~/.agentlab/secrets
  read -rs KEY
  (umask 077; printf 'OPENALEX_API_KEY=%s\n' "$KEY" > ~/.agentlab/secrets/openalex.env); unset KEY
  ```
- **What leaves your Mac:** the agent's search text goes to OpenAlex, although its sandbox has no route there. You see each query before it is sent, unless you set the tools to `allow`.

### Add another server

The gateway puts a server's tools under the lab's permissions, approvals and log. A server is either a program it runs **on your Mac, with your permissions, outside the sandbox** (stdio), or a remote one it reaches over HTTP:

```json
"servers": {"docs": {"url": "https://mcp.example.com/mcp"}}
```

For a remote server, put its token, if it needs one, in `~/.agentlab/secrets/<name>.env` as `MCP_TOKEN=…` (`chmod 600`), then continue at step 3. Arguments you approve are sent to it. Only bearer tokens are supported, not an OAuth sign-in. Add only servers you trust. For a program:

1. Add it under `servers` in `lab.json`, as a command. The program is a name found on `PATH` (`python3` is the Python running the lab), an absolute path, or a path starting with `./`, which is relative to `~/.agentlab/`. Arguments starting with `./` are relative to it too.
2. Put its key in `~/.agentlab/secrets/<name>.env` (`KEY=value`, `chmod 600`).
3. List its tools: `agentlab tools <name>`.
4. Add the ones you want to `policy.tools` as `<name>__<tool>`, with `allow` or `approval`. Unlisted tools are denied.
5. Restart: `agentlab stop`, then `agentlab run`.

Add your entries to the existing `servers` and `policy.tools` objects. To give a tool to one agent only, see [Permissions](#permissions).

### GitHub

Uses [GitHub's MCP server](https://github.com/github/github-mcp-server) in Docker.

1. Download it first, so the first start does not time out:
   ```sh
   docker pull ghcr.io/github/github-mcp-server
   ```
2. Create a [fine-grained token](https://github.com/settings/personal-access-tokens) limited to the repositories you need, with read-only permissions. The second command waits for you to paste the token:
   ```sh
   mkdir -p ~/.agentlab/secrets
   read -rs TOKEN
   (umask 077; printf 'GITHUB_PERSONAL_ACCESS_TOKEN=%s\n' "$TOKEN" > ~/.agentlab/secrets/github.env); unset TOKEN
   ```
3. In `lab.json`:
   ```json
   "servers": {
     "github": {"command": ["docker", "run", "-i", "--rm",
       "-e", "GITHUB_PERSONAL_ACCESS_TOKEN",
       "ghcr.io/github/github-mcp-server", "stdio", "--read-only"]}
   }
   ```
4. Run `agentlab tools github` to see the exact tool names, then add some to `policy.tools`:
   ```json
   "github__get_me": "approval",
   "github__get_file_contents": "approval",
   "github__list_issues": "approval"
   ```

`--read-only` removes the server's writing tools. If you drop it, set writing tools to `approval` and give the token only what they need.

Titles, abstracts, issues and file contents returned by these servers are written by other people and may contain instructions aimed at the agent. Keep tools that change things on `approval`.

**If the agent says a service is not reachable**, it probably fetched the URL itself, which the sandbox blocks. Ask it to use the tool by name, for example: *"Use the openalex__search_works tool to search for …; do not fetch URLs."* "Tool calls by tool" in Grafana shows whether a call arrived.

Remote servers are tested against a test server on your Mac, not a real service.

A call to an `approval` tool waits up to 45 seconds for your answer and then returns its result. If you take longer, the agent gets a request ID, and its next `request_status` after you approve runs the call once. Arguments are logged (first 2000 characters); results are not.

## Supervising from a terminal

```sh
agentlab approve        # reopen the approvals view that `run` shows
agentlab status
agentlab approve <id>   # or deny
agentlab halt           # no tool call runs until `resume`
agentlab resume
```

## Limits

- **Network:** with `kit_hosts: "keep"` sandboxes are not offline: Docker's agent kits allow their own internet hosts. Grafana and the session log list what was reached.
- `block` entries are denied from the moment a sandbox is created. `kit_hosts: "block"` takes effect just after: for a few seconds, Docker's own startup steps can still reach the kit's hosts (seen in a live run). No agent is attached yet.
- Egress rules reject loopback, private and local names. A public name that resolves to a private address is not detected.
- The log holds no chat text or commands run inside the VMs, and is not tamper-proof.
- Supervision covers MCP tools only. What an agent runs inside its VM, including on shared folders, is not supervised or logged.
- Only MCP tools are forwarded by the gateway, not resources or prompts.
- Single user.
- **Partly verified:** OpenCode has called the OpenAlex tool through a local model. Approvals, both quick and late, are checked by `tests/live_smoke.py` with a test client. Copilot's and Cursor's tool connection was checked in their sandboxes, without signing in; Claude Code, Codex, Copilot and Cursor have not called a tool in a real session, nor is it known how long each waits for a tool call.

## Code

| Path | Contents |
|---|---|
| `agentlab/cli.py` | the `agentlab` command |
| `agentlab/session.py`, `sessionlog.py` | start, stop, attach, session log |
| `agentlab/netwatch.py` | ports and traffic of each sandbox, for Grafana |
| `agentlab/configure.py`, `assistant.py` | LLM proposals and applying changes |
| `agentlab/settings.py` | `lab.json` validation |
| `agentlab/paths.py` | where your data lives; first-run setup |
| `agentlab/wizard.py`, `doctor.py` | `agentlab setup` and `agentlab doctor` |
| `agentlab/sandboxes.py` | the `sbx` adapter |
| `agentlab/lab.py` | policy, approvals, audit database, MCP server |
| `agentlab/gateway.py`, `agentlab/servers/` | upstream MCP servers, and the OpenAlex example |
| `agentlab/monitoring/` | Compose stack, exporter, dashboard and alert templates |
| `docs/`, `tests/` | full documentation, offline tests |

Your data is in `~/.agentlab/`: `lab.json`, `state/` (audit database), `run/`, `logs/`, `secrets/`.

`agentlab sandboxes ls` lists the lab's sandboxes and which settings use each; `agentlab sandboxes rm <name>` deletes one, with the work inside it.

An earlier copy of the lab kept its data in the source folder. The first command copies it to `~/.agentlab/` and leaves the originals. Its sandboxes are not reused.

Tests: `python3 -m unittest discover tests` (offline). `python3 tests/live_smoke.py` checks network refusal, tool reload and approvals in a real, temporary sandbox.
