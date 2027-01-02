# Dr.Tako documentation

The reference: every command and setting, and how the lab behaves. For step-by-step tasks, see the [guide](GUIDE.md).

1. [Concepts](#1-concepts)
2. [Installation](#2-installation)
3. [Running a session](#3-running-a-session)
4. [Configuration reference](#4-configuration-reference)
5. [Permissions and approvals](#5-permissions-and-approvals)
6. [Network and shared folders](#6-network-and-shared-folders)
7. [Gateway servers](#7-gateway-servers)
8. [Changing settings with an assistant](#8-changing-settings-with-an-assistant)
9. [Monitoring](#9-monitoring)
10. [Logs and data](#10-logs-and-data)
11. [Security model and limits](#11-security-model-and-limits)
12. [Troubleshooting](#12-troubleshooting)
13. [Uninstalling](#13-uninstalling)
14. [Developer guide](#14-developer-guide)

## 1. Concepts

```
              Your computer                                Sandbox VMs
 ┌─────────────────────────────────────────┐        ┌──────────────────────┐
 │ dr-tako run terminal ─ approve         │        │ Claude Code          │
 │        │                                │  MCP   │ Codex                │
 │   lab.py: policy + audit database  ◄────┼────────┤ OpenCode             │
 │        │                                │        │  (one VM each)       │
 │        └── gateway ── your MCP servers  │        └──────────┬───────────┘
 │ llama.cpp / Ollama  ◄───────────────────┼───────────────────┘ model calls
 │ Exporter → Prometheus → Grafana (view)  │
 └─────────────────────────────────────────┘
```

| Term | Meaning |
|---|---|
| Sandbox | A virtual machine created by `sbx`, one per agent |
| Tool | An action an agent can request over MCP |
| Policy | Which tools are allowed, need approval, or are denied |
| Gateway server | Any MCP server you plug in; it runs on your computer |
| Session | Everything between `dr-tako run` and `dr-tako stop` |
| Project settings | A per-folder file that overrides `lab.json` when you run in that folder |
| Clone | A private copy of a Git repository for the agent; its commits come back at `stop` |

**What is supervised:** MCP tool calls. **What is not:** whatever an agent does inside its own VM, including changes to folders you share with it.

## 2. Installation

| Requirement | Notes |
|---|---|
| Python 3.10 or later | uv can fetch it for you. Textual, for the full-screen and guided screens, is installed with Dr.Tako |
| [Docker Sandboxes](https://docs.docker.com/sandboxes-cli/install/) (`sbx`) | Run `sbx login` once. Tested with 0.57 |
| Docker with Compose | For Grafana, and for a tool server that runs in Docker. Without it, `run` starts without Grafana and says so |
| A model | llama.cpp on port 8080 or Ollama on port 11434, serving the model named in `lab.json`; or a hosted account or gateway |
| Claude Code CLI (optional) | Only for `config ask --claude` and `config chat --claude` |


```sh
uv tool install dr-tako     # or: pipx install dr-tako
sbx settings set ssh.agentForwardingEnabled false     # once: the lab refuses to start otherwise
sbx daemon restart
```

To upgrade, stop your sessions (`dr-tako stop --all`), then `uv tool upgrade dr-tako` or `pipx upgrade dr-tako`. To install
from a source folder instead: `uv tool install .`, or `pip install -e .` in a virtual environment to work on the code.

The first command creates `~/.dr-tako/` (or `DR_TAKO_HOME`) for your settings and data; `lab.json` in this document
is the one there.

### Coming from Agent Lab

The project was called Agent Lab. Before installing, stop its sessions (`agentlab stop --all`), then
`pip uninstall agentlab`.

- **Copied** on the first run, if you did not name a data folder: `lab.json`, project settings, secrets, logs and the
  audit history, from `~/.agentlab` to `~/.dr-tako`. The old folder is left as it is.
- **Made again:** sandboxes (sign in again where you use an account) and Grafana's volumes, so dashboards start empty.
- **Renamed, to set yourself:** `AGENTLAB_HOME` is now `DR_TAKO_HOME`; a gateway key stored as `agentlab-gateway` must be
  typed again when you choose the gateway; the beginner folders are now under `~/Dr-Tako`.
- **Left behind**, for you to delete when you no longer need them: `sbx ls` lists sandboxes named `agent-lab-…`
  (`sbx rm <name>`), `docker volume ls` the volumes `agentlab-observability_*`, and `sbx settings` may still hold model
  providers named `agentlab-…`.

**Platforms.** Built and run on an Apple Silicon Mac. On **Linux** the unit tests pass, but no sandbox, Grafana stack or
terminal window has been tried. `sbx` needs Ubuntu 24.04 or later with KVM, and your user in the `kvm` group
(`sudo usermod -aG kvm $USER`, then sign in again). The agent window opens in the first of `x-terminal-emulator`,
`gnome-terminal`, `konsole`, `xfce4-terminal`, `alacritty` or `xterm`; otherwise `run` prints the `dr-tako attach`
command.

### Host settings the lab changes

For local models, `dr-tako run` sets `feature.model`, `model.server.enabled` and an entry in `model.providers`. These affect all of `sbx` on your computer, not only the lab. It then restarts the `sbx` daemon, unless a sandbox is active, in which case it changes nothing and says so. [Section 13](#13-uninstalling) shows how to undo this.

## 3. Running a session

### Commands

```sh
dr-tako                                    # guided mode or full-screen interface
dr-tako run [agent]                        # opencode (default), claude, codex, copilot, cursor, shell
dr-tako attach <agent>                     # reopen a running agent
dr-tako stop [--all] [--remove]            # this folder's session, or all; --remove deletes the sandbox and its work
dr-tako approve [id] | deny <id>           # section 5
dr-tako status | halt | resume
dr-tako grant|revoke folder|host <value>   # section 6
dr-tako setup                              # choose the model
dr-tako project                            # this folder's own settings
dr-tako config ask "…" | chat | apply      # section 8
dr-tako tools <server>                     # what a gateway server offers
dr-tako connect github|bibliography|openalex   # add a ready-made server, each tool asking
dr-tako sandboxes ls | prune | rm <name>
dr-tako git status | diff | commit | apply | sync | discard | push   # in a repository with a clone
dr-tako update [agent]                     # download newer agent images
dr-tako doctor
dr-tako uninstall                          # section 13
```

| `run` option | Does |
|---|---|
| `--rw`, `--ro`, `--clone`, `--no-folder` | how the current folder is shared |
| `--skills FOLDER` | copy the skills in this folder into the sandbox ([guide](GUIDE.md#your-skills)) |
| `--model local\|anthropic\|openai\|gateway\|own` | where the model runs, for this session |
| `--network provider\|all` | only what the model needs, or all the agent kit's hosts |
| `--no-grafana` | start without Grafana |
| `--no-terminals`, `--no-browser`, `--no-notify` | no agent window, Grafana tab or desktop notification |

The guided mode and the full-screen interface are described in the [guide](GUIDE.md#start-here-the-guided-mode). They
run the same `run` and `stop` commands. Which one `dr-tako` opens is kept in `ui.json`.

### The current folder

It is shared read and write at the same path, and the agent starts in it. A `:ro` or `:clone` entry for it in the
settings applies instead, unless a flag says otherwise. It passes the same checks as any [shared folder](#shared-folders);
if refused, `run` stops and suggests `--no-folder`. With `--ro`, the agent starts in an
[empty scratch folder](#shared-folders).

### Start and stop

`run` checks requirements, applies the policy, sets up model routing, starts Grafana, creates or reuses the sandbox,
applies network blocks, opens the agent's terminal, then asks for approvals where you ran it. If a step fails, it stops
what it had started. Ctrl+C closes only the approvals view: stop with `dr-tako stop`.

The first time, `sbx` asks in the agent's terminal whether a new sandbox may reach `localhost:17434`, its model service.

`stop`:

1. fetches the commits of a clone into your repository;
2. halts tool calls, or with other sessions running, cancels this one's requests;
3. removes [added access](#added-while-running) and stops the sandbox;
4. writes the session log, and stops Grafana after the last session.

Sandboxes and Grafana data are kept. It exits with an error if something could not be stopped, an added access could
not be removed, or `--remove` had to keep a sandbox; run it again after fixing the cause.

`attach` refuses a session that is stopping or whose start was interrupted.

### Several sessions

One per `run`: other projects, or other agents on the same one. The same agent with the same settings runs once. They
share the audit database, the policy, the halt switch and Grafana:

- `halt` stops the tools of all. Stopping one session cancels only its requests; stopping the last one halts.
- Starting with a changed `policy` cancels every waiting request.
- A model that needs `sbx` to restart cannot be started while sandboxes run.
- Two agents writing in the same folder can overwrite each other's work.

### When a sandbox is reused

A sandbox's name comes from the data folder, the agent and its settings, including shared folders. The same settings
reuse it with its contents. Any change makes a **new** one and keeps the old one until you delete it
(`sandboxes rm`, `sandboxes prune`, or `stop --all --remove`).

Before reusing one, `run` compares it with the settings:

- **More access than the settings give** (folders, write access, published ports, allowed hosts): it is not used. The
  message lists each extra and, where there is one, the command that removes it. Nothing is removed for you.
- **Less access:** left as it is.
- **`sbx` cannot be asked:** it is not used.

`run` and `doctor` warn about global `sbx` allow rules, which open a host to every sandbox. A sandbox whose creation was
interrupted was never attached: the next `run` makes it again. A session interrupted while starting shows as
`interrupted`; `dr-tako stop` cleans it up.

**Clones are not deleted blindly.** `stop --remove`, `sandboxes rm` and `prune`, and `uninstall` first fetch the
commits, and keep the sandbox if it has changed or new files, stashes, commits on no branch, or cannot be asked.
`sandboxes rm --discard <name>` deletes it anyway; if fetching itself fails, run `sbx rm --force <name>`, then
`sandboxes rm <name>`. Files that Git ignores, other worktrees and files outside the clone are not looked at. A clone
made by an earlier version from a `:clone` setting that changed since cannot be traced: fetch from it yourself.

### Working with a clone's commits

`dr-tako git` ([guide](GUIDE.md#review-and-take-over-the-agents-work)) fetches from the sandbox when you ask, starting
it if needed and stopping it again if it was stopped. Options: `--sandbox NAME`; `diff --uncommitted | --from BRANCH`;
`commit -m MSG`; `apply --pick | --branch NAME | --from BRANCH`; `sync --merge`;
`push --remote NAME --branch NAME --pr`; `--yes` where it asks.

It keeps in your repository: `refs/sandboxes/<sandbox>/` (the clone's branches) and `refs/dr-tako/<sandbox>/`
(`head`, `snapshot`, `commit`, and `discarded/…`, the copies of what you threw away). Git never deletes these on its
own: `git update-ref -d <ref>` removes one.

### Agent images

After an agent's first sandbox, the lab records its `sbx` kit's digest in `run/images.json` and creates new sandboxes
from it, from `sbx`'s cache when possible. Sandbox names do not depend on it. `dr-tako update` records the newest
version through a temporary, empty sandbox; on failure the old one stays. Custom images are not affected. `doctor` and
the full-screen interface report a version older than 30 days. `sandboxes ls` shows each image as `current`, `older` or
`custom`.

## 4. Configuration reference

`lab.json` is strictly validated: a missing or unknown field is an error. [Commented examples](../dr_tako/examples/) explain each field.

`defaults` holds the sandbox fields shared by all agents, and `sandboxes.<agent>` only what differs. `policy.agents` may likewise list only the agents and modes that differ. When the lab saves the file (`config ask`, `config chat`, `setup`), it rewrites it in this short form. A version 2 file is converted at the first command and kept as `lab.json.v2`.

**Per-project settings** (`dr-tako project`) are in `~/.dr-tako/projects/<name>-<hash>.json`:
`{"project": "…", "defaults": {…}, "sandboxes": {…}}`. Only sandbox fields. They apply over `lab.json` when you run in
that folder; `--model` and `--network` come last.

### When changes take effect

| Change | `config ask`, `config chat` | By hand, then `dr-tako config apply` | By hand only |
|---|---|---|---|
| `policy` | Immediately | Immediately | Next start |
| `grafana` (except `enabled`) | Immediately | Immediately | Next start |
| `grafana.enabled`, `sandboxes` | Next start (a new sandbox) | Next start (a new sandbox) | Next start (a new sandbox) |
| `servers` | Not possible | Next start | Next start |

### `sandboxes.<claude|codex|opencode|shell|copilot|cursor>`

`shell`, `copilot` and `cursor` use their own account or no model: `engine` is `builtin`, `model` null and `host_services` empty, whatever `defaults` says, and `--model` does not apply. `opencode` may also be `builtin`: it then brings its own models and providers (`--model own`, which keeps the kit's hosts open). `kit_hosts` defaults to `keep` for Copilot and Cursor and `block` for the shell. `sbx` connects the lab's tools to every agent except Cursor, for which the lab writes `~/.cursor/mcp.json` inside the sandbox.

| Field | Values | Meaning |
|---|---|---|
| `engine` | `llamacpp`, `ollama`, `openai`, `anthropic`, `gateway`, `builtin` | Where the model runs |
| `model` | name or null | null uses the agent's own default; only for `anthropic` (Claude), `openai` (Codex), either (OpenCode) |
| `cpus` | 1–16 | Virtual CPUs |
| `memory_mb` | 512–32768 | VM memory |
| `context_tokens` | 2048–131072 | Context size recorded for the model |
| `egress` | up to 20 `host:port` | Extra hosts to open |
| `host_services` | `[]` or `["localhost:17434"]` | The model service on your computer: listed (and allowed when `sbx` asks) or blocked |
| `kit_hosts` | `keep`, `block` | Keep or deny the hosts built into the agent |
| `block` | up to 50 hosts | Hosts to deny |
| `folders` | up to 8 `/path:ro`, `/path:rw` or `/path:clone` | Folders of yours to share. `:clone` (a Git repository, first, at most one): the agent works on a private copy; see the [guide](GUIDE.md#work-on-a-clone) |
| `skills` | null or a folder | Your [skills](GUIDE.md#your-skills), copied in at each start (claude, codex, opencode). Changing it keeps the sandbox. At most 500 files and 20 MB |
| `image` | null or an image reference | Container image instead of the agent's own; must contain the agent. [Guide](GUIDE.md#your-own-image) |
| `ports` | up to 8 ports, 1024 to 65535 | Sandbox ports published on `127.0.0.1` of your computer, with the same number |
| `servers` | null (every server), or server names | The tool servers the sandbox is offered and may call. `[]`: none |

`context_tokens` does not resize your model server; set the server's own context to match.

Hosted engines and the LLM gateway, their credentials and the `--model` and `--network` flags are described in the [guide](GUIDE.md#models-and-accounts). They send your prompts off your computer and may cost money.

### `policy`

| Field | Meaning |
|---|---|
| `version` | Always 2 |
| `tools` | Shared mode of every tool. `request_status` is required |
| `agents.<agent>.allow`, `.approval`, `.deny` | Tools whose mode differs for this agent |
| `approval_ttl_seconds` | 10–3600: how long a request, or an approved call not yet collected, waits |

### `servers`

`{"<name>": {"command": ["program", "argument", "..."]}}`. The program is a name found on `PATH` (`python3` is the Python running the lab), an absolute path or a `./` path; items starting with `./` are relative to the data folder. Or `{"<name>": {"url": "https://…"}}` for a remote server; plain `http` only to this machine, and no credentials in the URL. Up to 16 servers. Names use lowercase letters, digits and hyphens. `"opt_in": true` gives a server only to sandboxes whose `servers` setting names it; `connect` sets it. See [section 7](#7-gateway-servers).

### `gateway`

`null`, or `{"url": "https://…", "wire": "openai" | "anthropic", "model": "…"}`: a company LLM gateway, used by `--model gateway`. Written by hand, or by the form that both full-screen interfaces show when you choose the gateway. Its key is stored by `sbx` under a name made from the data folder and the address (`dr-tako doctor` shows it), so a new address, or another data folder, asks for its own key.

### `grafana`

| Field | Values |
|---|---|
| `enabled` | true, false |
| `port` | 1024–65535 (default 3001) |
| `refresh` | `5s`, `10s`, `30s`, `1m` |
| `time_range` | `15m`, `1h`, `6h`, `24h`, `7d` |
| `retention_days` | 1–90 |
| `hidden_panels` | panel titles to remove |
| `alerts.approval_age_fraction` | 0.1–0.95 of the approval lifetime |
| `alerts.denied_calls` | 0–1000 |
| `alerts.window_minutes` | 1–60 |

## 5. Permissions and approvals

### How a mode is decided

Tools come from the servers in `lab.json` ([section 7](#7-gateway-servers)), plus one built in, `request_status` (allow
or deny), which reports on a request and collects an approved call.

1. A tool not in `policy.tools` is denied.
2. If it is in the agent's `allow`, `approval` or `deny` list, that mode applies.
3. Otherwise the shared mode in `policy.tools` applies.

The agent's identity is set when the lab registers its sandbox, not by the agent.

### Approving

Answer in the `dr-tako run` terminal, on the full-screen or guided screen, or with `dr-tako approve [id]` and
`dr-tako deny <id>`. The request shows the agent, its folder, the tool, the full arguments and the time left.

- Only `y` approves. Keys typed before the question appeared are discarded; on the screens, `y` and `n` are ignored for
  the first 0.8 seconds.
- A skipped request stays pending until it expires.
- The agent's call waits 45 seconds. Approved in time, it returns its result. Otherwise the agent gets a request ID,
  and the call runs once, when that sandbox calls `request_status` with it.
- A request unanswered, or approved and not collected, within `approval_ttl_seconds` expires. Up to 5 may be pending
  per agent. Any policy change cancels them.
- Notifications name the agent, project and tool, never the arguments, and come only from an open `run`, `approve` or
  full-screen window.

### Halt

```sh
dr-tako halt
dr-tako resume
```

Halt cancels waiting requests and refuses every tool call. It does not stop a sandbox, and a call already sent to a server cannot be recalled.

A call can wait behind another one for the same sandbox. Permission is therefore checked again at the moment it is sent: it is refused if the lab was halted, its session is stopping, the tool's mode no longer permits it, its request was cancelled, or its server is no longer the one in `lab.json`.

`dr-tako stop` halts too, and the next start resumes automatically. A halt **you** made stays until you run `resume`, and `dr-tako run` will refuse to start.

## 6. Network and shared folders

### Network

Traffic is denied unless a rule allows it. Each agent's Docker kit adds its own allowed hosts (the OpenCode list is much longer than the others).

| Goal | Setting |
|---|---|
| Open one more host | `"egress": ["pypi.org:443"]` |
| Deny some hosts | `"block": ["claude.com", "*.example.com"]` |
| Deny everything the kit opens | `"kit_hosts": "block"` |

- `egress` refuses loopback, private and local names, so a sandbox cannot be given your Grafana or other local services.
- A deny rule wins over an allow rule.
- `sbx`'s **global** allow rules open hosts to every sandbox. `run` lists them; the guided mode shows them before Start and refuses private data analysis while there are any. If the rules cannot be read, a sandbox with `"kit_hosts": "block"` is not started.
- As shipped, `defaults` sets `"block"`, which Claude Code, Codex and OpenCode use; Copilot and Cursor start with `"keep"` (they cannot work without the kit's hosts) and the shell with `"block"`. `"keep"` leaves the kit's hosts open.
- With a hosted engine, `"block"` leaves that provider's API and sign-in hosts open. It may break agent features that need other hosts.
- Blocks are applied just **after** a sandbox is created. During creation, Docker's startup steps can reach the kit's hosts for a few seconds. No agent is attached then.

A new `egress` entry applies to a **new** sandbox, not to a running one (the settings are part of a sandbox's identity, see [section 3](#when-a-sandbox-is-reused)). Inspect the rules with `sbx policy ls <sandbox>`, and the traffic with `sbx policy log <sandbox>`. How to open hosts and what that risks: [guide](GUIDE.md#give-an-agent-internet-access).

### Shared folders

`folders` entries share more than the current folder: absolute paths ending in `:ro`, `:rw` or `:clone` (tasks:
[guide](GUIDE.md#your-files)).

- **Refused:** `/`, your home folder or above, system folders (`/System`, `/Library`, `/Applications`, `/usr`, `/opt`,
  `/etc` and the like; on Linux also `/boot`, `/dev`, `/proc`, `/sys`, `/root`, `/var/lib` and others), `/mnt`, `/media`
  or `/home` as a whole, the shared temporary folders themselves, hidden folders and `~/Library`, the lab's code and
  data, the Python that runs it, and gateway server folders.
- **Overlaps:** refused are a read-only folder inside a writable one (the agent can rename a folder above it and put its
  own in its place) and anything overlapping a clone. A writable folder inside a read-only one is allowed. The current
  folder counts too.
- **Scratch folder.** When the current folder (or else the first listed) is `:ro`, the agent starts in an empty folder
  in `run/workspaces/`, because `sbx` needs a writable first folder. The lab links every shared folder there, including
  those added while running, and writes a `CLAUDE.md` and `AGENTS.md` naming them and the project's own instruction
  files. It never follows or overwrites what the agent made there. A running agent does not read the note again.
  `stop --remove` does not delete the folder. Read and write projects and clones have no scratch folder or note.
- A sandbox keeps the folder it started in: one made by an earlier version with a read-only project beside a writable
  folder gets the scratch folder only when it is made again.

### Added while running

`dr-tako grant folder|host`, or the buttons on the full-screen interface, change a running sandbox with `sbx mount`
and `sbx policy allow network`. Open the agent first: a folder can only be added while the sandbox runs.

- Same checks as `folders` and `egress`. Also refused: a clone, a folder overlapping one the sandbox has, a host that a
  deny rule covers.
- Recorded in the session, not in the settings, so the sandbox keeps its name. `--keep` also writes the project file.
- `sbx` keeps mounts and rules across a stop, so `dr-tako stop` takes each one back and keeps the session open until it
  has. After `sbx stop`, the sandbox still has them until `dr-tako stop`.
- They appear in Grafana, the audit log and the session log.

## 7. Gateway servers

The gateway puts any stdio MCP server under the lab's policy, approval and audit. A server whose code is in a folder an agent can see is refused, before it is run to list its tools. The lab finds the folders written in the server's command, also inside an option, a shell line or a Docker volume; not those that a script or a configuration file names.

> **Gateway servers run on your computer with your permissions, outside the sandbox.** An allowed or approved tool can do whatever that server can. Add only servers you trust.

### Adding one

The steps and examples are in the [guide](GUIDE.md#mcp-servers). Tools are named `<server>__<tool>`, and an agent only
sees tools that are not denied for it.

A running sandbox keeps the server program it started with. If its definition in `lab.json` is changed or removed and
not reloaded, its calls are refused until the session is restarted. Changing or removing a server on the full-screen
interface cancels its waiting requests. Changes inside the server's code or secrets file are not detected.

### Secrets

`~/.dr-tako/secrets/<server>.env` holds `KEY=value` lines and must be readable only by you (`chmod 600`). The server gets these plus a minimal environment (`PATH`, `HOME` and the like). Your shell's other variables are not passed on.

A key stays with the address or command it was first used with, noted in `secrets/<server>.for`. If the server changes, the key is not sent and the error says so; delete the `.for` file to allow the new destination.

### What the gateway does and does not do

- A remote server is spoken to over streamable HTTP, from your computer. Its `MCP_TOKEN` secret is sent as a bearer token; redirects are not followed; a proxy set in your environment applies to `https` servers. OAuth sign-in and the older SSE transport are not supported.
- Forwards `tools/list` and `tools/call` only; no resources, prompts, sampling or elicitation.
- Each sandbox starts its own copy of each server it uses, and keeps it while connected.
- A server has 60 seconds in all to answer a request, whatever it sends meanwhile; one response may be at most 1 MiB.
- A sandbox may have 16 requests in progress at once, and one message may be at most 64 KiB; further requests are refused.
- Arguments for an approval-mode tool may be at most 8,000 characters, so that you can read them.
- Tool names must use letters, digits, `_` and `-` (up to 64).
- Arguments are logged (first 2,000 characters). Result contents are not stored, only their size.

## 8. Changing settings with an assistant

### One request

```sh
dr-tako config ask "Deny Codex the OpenAlex search"
dr-tako config ask "Raise the denied-calls alert to 5" --claude
```

It prints each change, marking those that alter access with `ACCESS`, and **saves only if you answer `y`**.

| Backend | Sends your request, settings and host facts to |
|---|---|
| Local model (default) | llama.cpp on your computer (not Ollama) |
| `--claude` | Anthropic, through your `claude` login, with all tools disabled |

A change of engine or model that would send prompts and project data outside this computer (a hosted engine, the gateway, a `:cloud` model) counts as an access change, and is said to be one. `ask`, `config chat` and `setup` save only if `lab.json` has not changed since they read it, and put it back if the permissions cannot be applied.

`dr-tako config ask` cannot see or set server commands, folder paths, images or ports. Proposals are recorded in the audit log, whether or not you accept them.

### Conversation

```sh
dr-tako config chat [--project] [--claude]
```

An assistant primed with `dr_tako/briefing.md` (a test fails if it misses a setting) asks what you want, then proposes
changes.

- Each model reply must be JSON `{"say", "changes", "done"}`, else it is refused and retried once. At most 20 turns and
  4,000 characters per message.
- Changes go through the same validation as a hand edit.
- It may propose `folders`, `image` and `ports`, unlike `config ask`, because you confirm **each access change on its
  own**. It cannot touch `servers` or `gateway`.
- It saves to `lab.json` (not if the file changed meanwhile) or, with `--project`, to this folder's project file.
- The audit log records the proposal and accepted changes, not the conversation. `--claude` asks before sending.

`dr-tako config apply` pushes a hand-edited `lab.json` to the running lab: permissions and Grafana.

## 9. Monitoring

Grafana: `http://127.0.0.1:3001`. `dr-tako run` opens the Dr.Tako dashboard in your browser, with no login: a visitor can only view. To edit, sign in as `admin` with the password in `~/.dr-tako/grafana-password`. Use `127.0.0.1`: other names, `localhost` included, are redirected to it. With several sessions, choose sandboxes with the **Sandbox** selector at the top; approval and tool-call panels cover all sessions. Grafana only reads: it shows how many requests wait, and you answer in the approvals view. It shows no arguments or request IDs.

**Panels:** Sandbox, Published ports, Blocked destinations, Pending decisions, Data in and out, Requests per destination, Allowed destinations, Blocked attempts, Allowed outbound rules, Published ports (into the sandbox), Listening inside the sandbox, Shared folders, Tool calls by tool, Firing alerts.

**Where the network data comes from.** While a session runs, its `dr_tako/netwatch.py` writes `state/network/<sandbox>.json` in the data folder every 5 seconds, and the exporter reads them all:

| Data | Source |
|---|---|
| Destinations, counts, last seen | `sbx policy log` |
| Outbound rules, without the blocked ones | `sbx policy ls` |
| Published ports | `sbx port ls` |
| Shared folders | the session record |
| Bytes, listening ports | `/proc/net` read with `sbx exec` |

`sbx exec` would start a stopped sandbox, so it is used only while the sandbox runs, and `stop` ends the collector before stopping it. If the agent exits between that check and the command, the sandbox runs again until `dr-tako stop`. Bytes and listening ports come from inside the VM and can be falsified by an agent with root there. Request contents, URLs and per-destination volume are not recorded. Counts run from when the sandbox was created. At most 50 hosts per verdict are listed; the rest are summed as `other`.

| Alert | Fires when |
|---|---|
| `DrTakoExporterUnavailable` | Metrics cannot be scraped for 30 s |
| `DrTakoDatabaseUnavailable` | The audit database cannot be read for 30 s |
| `DrTakoApprovalWaiting` | A request is near expiry |
| `DrTakoPolicyErrors` | More than `denied_calls` refused or failed calls in the window |
| `DrTakoPortPublished` | A port is published into the sandbox that `ports` does not list |
| `DrTakoNetworkCollectorStale` | No observation for more than a minute |

Alerts appear in Grafana; nothing is sent anywhere.

Network metrics also carry `sandbox`, `agent` and `where` (the selector's name for the sandbox). **Metrics** (prefix `dr_tako_`): `database_available`, `halted`, `policy_revision`, `pending_approvals`, `oldest_pending_seconds`, `approval_ttl_seconds`, `mcp_calls_total{tool,result}`, `session_events_total{outcome}`, `unclosed_sessions`, `approval_outcomes{decision}`, `last_event_timestamp_seconds`, `sandbox_running`, `sandbox_bytes_total{direction}`, `network_requests{host,verdict}`, `network_last_seen_seconds{host,verdict}`, `allow_rule{resource}`, `published_port`, `sandbox_listening_port{address,port}`, `shared_folder{path,access}`, `network_sample_timestamp_seconds`, `network_source_failed{source}`.

The exporter and Prometheus are on a private Compose network. Grafana is also on a second network so its port can be published, which gives it outbound access.

## 10. Logs and data

### Session log

`dr-tako stop` writes `logs/<session-id>/`:

- `summary.md`: access granted, event counts, approvals, configuration changes, alerts, network hosts, errors, and any source that could not be read.
- `session.jsonl`: one record per line with `time`, `source` (`audit`, `network`, `alert`, `container`) and details.

Network records come from `sbx` and are cumulative for a reused sandbox. Logs contain tool arguments and your assistant requests, so treat them as private. They do not contain chat text or commands run inside the VMs.

### Where data lives

All but the last three are in `~/.dr-tako/`.

| Location | Contents |
|---|---|
| `lab.json` | Configuration |
| `projects/` | Per-folder settings made by `dr-tako project` |
| `state/lab.sqlite` | Policy, halt state, requests, audit events |
| `state/network/` | What each running session's collector last saw |
| `run/` | Running sessions, rendered Grafana files, known sandboxes, cached image versions (`images.json`), scratch folders |
| `ui.json` | Whether `dr-tako` opens the guided or the full-screen interface |
| `logs/` | Session logs |
| `secrets/` | Gateway server secrets |
| `grafana-password` | Grafana password |
| Docker volumes `dr-tako-observability_*` | Grafana and Prometheus data. Another data folder has its own, named `dr-tako-observability-<8 characters>_*` |
| `sbx` | Sandboxes, their rules, MCP registrations, model settings |
| `~/Dr-Tako/` | The guided mode's `demo` and `research` folders |

Two data folders can run Grafana at the same time if their `grafana.port` differ. Files here are replaced in one step, so an interrupted write leaves the old one. The audit history is never deleted by the lab.

To reset the audit history, stop the lab and delete `~/.dr-tako/state/`. Session logs are kept.

## 11. Security model and limits

**Protections**

- Each agent runs in its own VM, with no host folder unless you share one.
- Tools are denied unless listed; refusals are recorded.
- Approvals are typed in a terminal on your computer. There is no network approval interface, and agents have no approval tool.
- Agents cannot reach Grafana through `egress`, which refuses local addresses.
- A sandbox with more access than its settings give is not reused.
- Skills are copied, not shared, from the folder you name: links inside a skill, hidden files and the lab's data folder are left out or refused. The configuration assistant cannot set the folder.
- A clone with work that a fetch would not bring is not deleted unless you ask.
- `dr-tako git` shows what a clone holds from objects fetched to your computer, with control characters made visible,
  no external diff program and no text conversion. `apply` and `push` take the commit that was shown, by its id.
  `commit` makes the commit on your computer; the sandbox only takes it.
- `stop` lists the Git configuration and hooks that changed in a folder shared read and write. It cannot tell the agent's changes from yours, and does not undo them.
- `dr-tako git apply` runs no Git hook, and marks files that can run code later. The list of those is by name and
  cannot be complete: read the diff.
- A tool server whose code is in a folder an agent can see is refused, so an agent cannot rewrite what runs on your computer.
- Server commands can be changed only by you: in `lab.json`, or on the full-screen interface, which shows the command and asks before running it. The configuration assistant cannot touch them.
- Access is added while running only by you, from your computer; agents have no tool for it. Each addition is confirmed, recorded, and removed when the session stops.
- The configuration assistant's replies are untrusted: validated like a hand edit, and each access change is confirmed by you.
- Child processes get a minimal environment, so API keys in your shell are not passed on.
- Logs, database and password files are created readable by you only.

**You are trusting**

- Docker Sandboxes to enforce the VM, network and folder boundaries.
- Every gateway server, fully.
- Every program running as you on your computer: it can approve requests and edit the lab.

**Limits**

- Text returned by a gateway server is untrusted and reaches the agent; it may try to steer it.
- Commands inside a VM are neither supervised nor logged.
- A public `egress` name that resolves to a private address is not detected.
- The audit log is not tamper-proof.
- Single user.
- The Grafana dashboard needs no login to view. Every program and user on this computer can read it (sessions, sandboxes, tool names, approval counts), and so can a gateway server that fetches local addresses, whose answers reach the agent. Set `grafana.enabled` to false if that matters.

**Verified live** (macOS, `sbx` 0.57.0, dates in December 2026):

- OpenCode with a local model (devstral through llama.cpp) called the OpenAlex tool through the gateway. An approval 10 s after the request returned the result directly; an approval 55 s after returned a pending id, and the agent's `request_status` call then collected the result. Both are in the session log. The model took 15 to 20 s to issue the call, so it adds to the wait.
- Shared folders: `--ro` (reads work, writes fail with "Read-only file system"), `:clone` (commits come back at `stop`, the working tree is untouched), a read-only project with a scratch folder for `shell`, `opencode`, `claude` and `codex` sandboxes.
- Network: an unlisted host is refused; an `egress` entry opens its host in a new sandbox, and removing it closes it again.
- `dr-tako git` in a `shell` sandbox with a clone: `status`, `diff`, `commit`, `apply`, `sync`, `discard` and `push` to a local bare remote.
- Published ports (and the alert for one not in `lab.json`), a custom image, and `config chat` with a local model on five scenarios.

**Not verified:** Claude Code, Codex, Copilot and Cursor calling a tool in a real session, and how long each waits (Copilot's and Cursor's connection was checked in their sandboxes, without signing in); the GitHub server; opening an assistant from the guided mode and getting an answer, and its account choices; gateway servers over HTTP (tested against a local test server only); a web-fetch server. Linux: unit tests only. The [manual test plan](MANUAL_TESTS.md) lists what to run by hand.

## 12. Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| Anything at start | `dr-tako doctor` |
| `Cannot share the current folder` | Run from a project folder, or add `--no-folder` |
| `opencode mcp list` shows no server just after start | Ask again after a few seconds |
| Agent says OpenAlex (or another tool's service) is not reachable | It probably fetched the URL, which is blocked. Name the tool in your prompt, e.g. `openalex__search_works`; do not add the host to `egress`. To open other hosts on purpose: [Give an agent internet access](GUIDE.md#give-an-agent-internet-access) |
| `… has more access than your settings give` | Something was opened outside the lab. Run the removal command it shows, or delete the sandbox |
| `Settings changed: … is not reused` | A new sandbox is made. Fetch what you need from the old one, then `dr-tako sandboxes rm <name>` |
| `kept …: its clone has …` | Run the agent there again and commit, or `dr-tako sandboxes rm --discard <name>` |
| `Starting this session was interrupted` | `dr-tako stop`, then `dr-tako run` |
| `Stop is incomplete` | Read the notes above it, fix the cause, run `dr-tako stop` again |
| `A folder can only be added to a running sandbox` | Open the agent first |
| `model '…' is not served at …` | Start the model server, or change `model` |
| `Disable SSH forwarding…` | Run the two commands in section 2 |
| `The lab was halted by hand` | `dr-tako resume` |
| `… is already running here` | `dr-tako attach <agent>`, or `dr-tako stop` |
| `Several sessions are running and none is for this folder` | Run `stop` from a project's folder, or add `--all` |
| `A stop did not finish` | `dr-tako stop --all` |
| `This model needs sbx to restart` | Stop the running sandboxes (`dr-tako stop --all`, `sbx stop`) and run again |
| `Grafana is not published on …` | The port is taken; change `grafana.port`. Do not type the password there |
| Grafana rejects the password | The data volume keeps the first password. Delete the volume (`docker volume rm dr-tako-observability_grafana-data`, with the lab stopped) or put the first password back in `grafana-password` |
| `Shared folder is not an existing absolute directory` | Fix or remove the entry; every command that reads `lab.json` fails until you do |
| `This folder may not be shared` | See the refused list in the [guide](GUIDE.md#share-a-folder) |
| Codex or OpenCode warns about missing OpenAI credentials | Shown at creation. Whether it matters with a local model is not verified |
| A gateway tool is missing | Check it is in `policy.tools` and not denied; look for `server_failed` in `dr-tako status` |
| `IsADirectoryError` naming a path under `run/monitoring/` | Docker leaves an empty folder where a mounted file has disappeared. `run` and `stop` now replace it. If the folder is not empty, or your version is older: `docker compose -p dr-tako-observability down`, delete `~/.dr-tako/run/monitoring` (under `DR_TAKO_HOME` if set), then `dr-tako stop`. The Docker data volumes are kept |
| Grafana did not open | Open `http://127.0.0.1:3001/d/dr-tako-supervision` yourself |
| An `egress` entry has no effect | It applies to a new sandbox: `dr-tako stop`, then `dr-tako run` ([guide](GUIDE.md#give-an-agent-internet-access)) |
| `mount policy denied`, or an allowed host still refused | `sbx` can get stuck once: `sbx daemon restart` (it stops all sandboxes), then run again |
| A clone's commits are missing | Only committed work is fetched, at `dr-tako stop` ([guide](GUIDE.md#work-on-a-clone)) |
| An approved call never ran | You answered after the 45 seconds it waits: the agent has to call `request_status` with its ID |
| Running an agent with `sbx exec` ignores the lab's model and is blocked from the agent's own | Start the agent with `dr-tako attach`, or `sbx run --name <sandbox> --provider … --model …`, which select the model |

## 13. Uninstalling

```sh
dr-tako uninstall
```

It lists what it will do and asks once (`--yes` skips the question). Then it stops every session, deletes the lab's sandboxes and the work inside them (after fetching the commits of clones; a clone that cannot be fetched is kept), deletes the Grafana and Prometheus Docker volumes (**shared by every data folder**) and removes from `sbx`'s `model.providers` only the entries whose name starts with `dr-tako-`. Other providers stay. Anything that fails is listed and the command exits with an error.

It does not touch settings that other tools may use, nor your data folder. It prints what is left for you to run:

```sh
sbx settings unset feature.model
sbx settings unset model.server.enabled
sbx daemon restart
uv tool uninstall dr-tako     # or pipx, or pip: it names the one you installed with
rm -r ~/.dr-tako         # settings, logs, secrets, audit database
```

## 14. Developer guide

| File | Role |
|---|---|
| `dr_tako/cli.py` | The `dr-tako` command: its arguments and subcommands |
| `dr_tako/tui.py` | The full-screen interface (needs Textual); slow actions run the command as a child process |
| `dr_tako/guided.py`, `dr_tako/tui_guided.py` | The guided mode: what its choices come to, and its screens |
| `dr_tako/logo.py` | The octopus as pixels, drawn with text characters |
| `dr_tako/tui_access.py`, `dr_tako/tui_widgets.py` | The interface's screens for access, servers and project settings, and shared pieces |
| `dr_tako/grants.py` | Folders and websites added to a running sandbox |
| `dr_tako/gitflow.py`, `dr_tako/tui_git.py` | `dr-tako git`: review and take over a clone's work, and its dialogs |
| `dr_tako/gitguard.py` | Notes the Git configuration and hooks of folders shared read and write, and what changed at `stop` |
| `dr_tako/skills.py` | Copying your skills folder into a sandbox |
| `dr_tako/session.py` | Start, stop, attach, grant and revoke |
| `dr_tako/configure.py` | `config apply`, `config ask` and the `config chat` conversation |
| `dr_tako/sessionlog.py` | Collects and writes the session log |
| `dr_tako/netwatch.py` | Ports and traffic of each sandbox, for Grafana |
| `dr_tako/settings.py` | `lab.json` schema, validation, diff |
| `dr_tako/sandboxes.py` | All `sbx` commands: routing, creation, network, folders |
| `dr_tako/lab.py` | Policy, approvals, audit database, MCP server |
| `dr_tako/gateway.py` | MCP client for upstream servers |
| `dr_tako/assistant.py` | LLM proposals and the chat turn; reads `briefing.md` |
| `dr_tako/briefing.md` | What the configuration assistant is told: concepts, rules, interview, recipes. Keep it in step with the settings (a test checks) |
| `dr_tako/paths.py` | Code and data locations, first-run setup |
| `dr_tako/desktop.py` | Opening a terminal window and the browser, and desktop notifications, on macOS and Linux |
| `dr_tako/wizard.py` | `dr-tako setup`: choosing the model |
| `dr_tako/reconcile.py` | Compares an existing sandbox with its settings before it is used again |
| `dr_tako/images.py` | Which version of each agent's kit new sandboxes use |
| `dr_tako/doctor.py` | `dr-tako doctor` (also warns about an untested `sbx` version) |
| `dr_tako/default-lab.json` | Settings of a new data folder |
| `dr_tako/examples/` | Examples of `lab.json` and project files, each described by the `// key: value` lines at its top; tests check that they stay valid |
| `dr_tako/tui_examples.py` | Their catalogue in the full-screen interface |
| `dr_tako/summary.py` | What a sandbox can reach: the rows every screen shows, and the fingerprint of what was confirmed |
| `dr_tako/servers/openalex.py` | Example gateway server (OpenAlex) |
| `dr_tako/servers/bibliography.py` | arXiv, BibTeX (Crossref), references and citations (Semantic Scholar) |
| `dr_tako/monitoring/` | Compose stack, exporter, Grafana and alert templates |
| `tests/` | Offline tests and their read/write gateway server; no sandboxes, containers or models touched |

```sh
python3 -m unittest discover tests
```

The tests of the full-screen interface (`tests/test_tui.py`) are mostly skipped without Textual: install with `pip install -e .` to run them all.

`python3 tests/live_smoke.py` runs a live check in a temporary `shell` sandbox: network refusal, tool reload and approvals. It uses a copy of the lab and removes the sandbox afterwards.

`.github/workflows/tests.yml` runs `ruff check .` (real errors only: syntax, unused and undefined names; the rules are in `pyproject.toml`) and the unit tests on Ubuntu and macOS once the repository is on GitHub. See also [CONTRIBUTING](../CONTRIBUTING.md) and [SECURITY](../SECURITY.md). The version number is in `dr_tako/__init__.py` only.

**Releasing.** `.github/workflows/release.yml` builds the package, checks it (`tests/check_package.py`) and publishes it with
PyPI's Trusted Publishing, so no token is stored.

Once, before the first release: add a *pending publisher* on [PyPI](https://pypi.org/manage/account/publishing/) and on
[TestPyPI](https://test.pypi.org/manage/account/publishing/), which are separate accounts. Project `dr-tako`, owner `jbobin`,
repository `dr-tako`, workflow `release.yml`, environment `pypi` on PyPI and `testpypi` on TestPyPI. If one differs, the
workflow fails with `invalid-publisher`.

Then, for each release:

1. Set the version, and the date in `CHANGELOG.md`, and merge.
2. Rehearse: run the **release** workflow by hand on `main`. It publishes to TestPyPI.
3. Push the tag `v` + version, for example `v0.8.0`: it publishes to PyPI. A version number can never be used twice.

**Changing things**

- **A setting:** add it to `dr_tako/settings.py` validation and `dr_tako/default-lab.json`; add dropdown values to `CHOICES`. If it widens access, include it in `settings.sensitive()`.
- **A tool:** add it as a gateway server.
- **A panel or alert:** edit the files in `dr_tako/monitoring/`. `render.py` expects the template values `[5m]`, `* 0.6)` and `[5m])) > 2`.
- **The MCP server's arguments:** raise `REGISTRATION` in `dr_tako/sandboxes.py` so sandboxes are recreated.
