# Agent Lab documentation

Agent Lab runs coding agents (Claude Code, Codex, OpenCode, Copilot, Cursor) or a plain shell in Docker Sandboxes, gives them supervised MCP tools, and records what happened. One file, `lab.json`, configures it. One command, `agentlab`, starts and stops it.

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
 │ agentlab run terminal ─ approve         │        │ Claude Code          │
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
| Session | Everything between `agentlab run` and `agentlab stop` |
| Project settings | A per-folder file that overrides `lab.json` when you run in that folder |
| Clone | A private copy of a Git repository for the agent; its commits come back at `stop` |

**What is supervised:** MCP tool calls. **What is not:** whatever an agent does inside its own VM, including changes to folders you share with it.

## 2. Installation

Built and run on an Apple Silicon Mac with `sbx` 0.57.0. **Linux:** the code handles it and the unit tests pass there, but no sandbox, Grafana stack or terminal window has been tried on it. `sbx` currently needs Ubuntu 24.04 or later with KVM, and your user in the `kvm` group (`sudo usermod -aG kvm $USER`, then sign in again); see [Docker's page](https://docs.docker.com/sandboxes-cli/install/). The agent window opens in the first of `x-terminal-emulator`, `gnome-terminal`, `konsole`, `xfce4-terminal`, `alacritty` or `xterm`; with no display or none of these, `run` prints the `agentlab attach` command.

| Requirement | Notes |
|---|---|
| Python 3.10 or later | Standard library only, except the full-screen interface (Textual: `pip install '.[tui]'`) |
| Docker with Compose | For Grafana, Prometheus and the exporter |
| [Docker Sandboxes](https://docs.docker.com/sandboxes-cli/install/) (`sbx`) | Run `sbx login` once |
| llama.cpp on port 8080, or Ollama on port 11434 | Must serve the model named in `lab.json` |
| Claude Code CLI (optional) | Only for the Claude assistant |

Install the command once, from the source folder:

```sh
pip install '.[tui]' # or `pip install -e '.[tui]'` to work on the code; without [tui], no full-screen interface
```

This adds `agentlab` to that Python. At the first command it creates `~/.agentlab/` for your settings and data, or `AGENTLAB_HOME` if set; `lab.json` in this document is the one there. If the source folder holds data from an earlier version, it is copied there and the originals are left.

Turn off SSH forwarding once. The lab refuses to start otherwise.

```sh
sbx settings set ssh.agentForwardingEnabled false
sbx daemon restart
```

### Host settings the lab changes

For local models, `agentlab run` sets `feature.model`, `model.server.enabled` and an entry in `model.providers`. These affect all of `sbx` on your computer, not only the lab. It then restarts the `sbx` daemon, unless a sandbox is active, in which case it changes nothing and says so. [Section 13](#13-uninstalling) shows how to undo this.

## 3. Running a session

```sh
agentlab run                                               # OpenCode (the default), on the current folder
agentlab run --ro                                          # share the current folder read only
agentlab run --rw                                          # read and write, even if the settings say clone or :ro
agentlab run --no-folder                                   # share nothing
agentlab run --clone                                       # work on a private clone of this Git repository
agentlab run --no-notify                                   # no desktop notification when a request waits
agentlab run claude                                        # or codex, copilot, cursor, shell
agentlab run claude --model anthropic --network provider   # this session's model and network
agentlab run --no-terminals                                # do not open the agent window
agentlab run --no-browser                                  # do not open Grafana
agentlab stop                                              # stop the session (this folder's, if several run)
agentlab stop --all                                        # stop every session
agentlab stop --remove                                     # also delete its sandbox and the work inside
agentlab stop --all --remove                               # delete every sandbox of the lab
agentlab doctor                                            # check the requirements
agentlab update [agent]                                    # download newer agent images
agentlab setup                                             # choose the model
agentlab project                                           # this folder's own sandbox settings
agentlab grant folder /data:ro | grant host pypi.org:443   # add to a running sandbox, until stop (section 6)
agentlab config ask "…" | chat | apply                     # change settings (section 8)
agentlab sandboxes ls | prune | rm <name>                  # the lab's sandboxes
agentlab uninstall                                         # remove what the lab put on your computer (section 13)
```

**The current folder** is shared read and write at the same path, and the agent starts in it. If `lab.json` or the project file lists that folder as `:clone` or `:ro`, a plain `run` does that instead; `--rw`, `--ro` and `--clone` say which you want. It is checked like any shared folder ([section 6](#shared-folders)); if it is refused, `run` stops and suggests `--no-folder`. With `--ro`, the agent starts in an empty scratch folder instead, because `sbx` needs a writable first folder, and finds your project at its usual path.

**What start does, in order:** checks requirements, applies the policy, configures model routing, starts Grafana and opens it, creates or reuses the chosen agent's sandbox, applies network blocks, opens its Terminal, then asks for approvals in the terminal where you ran it. If any step fails, it stops what it had started. Because that terminal stays busy, run `agentlab stop` from another one. Ctrl+C closes only the approvals view; the lab keeps running.

`agentlab run --no-grafana` starts one session without Grafana. For a first use, `agentlab` offers a [guided mode](GUIDE.md#start-here-the-guided-mode); the choice between it and the full-screen interface is kept in `ui.json` in the data folder.

**From one screen:** `agentlab` with no command starts (`n`) and stops (`s`) sessions too, and shows their waiting requests ([guide](GUIDE.md#the-full-screen-interface)). It runs the same `run` and `stop` commands, so the steps above apply, except that approvals are answered on that screen. Quitting it leaves the sessions running.

**First attach:** `sbx` asks whether each new sandbox may reach `localhost:17434`, its model service. Read the question and answer it in that agent's terminal.

**First test:** with the example server, ask an agent *"Search OpenAlex for papers on sparse blind source separation."* The request appears in the `agentlab run` terminal, and Grafana counts it as pending. Answer `y` within 45 seconds and the agent gets the result directly; after that it collects it with `request_status`, and you may have to tell it to.

**Several sessions** can run at once, one per `agentlab run`: other projects, or other agents on the same one. The same agent with the same settings runs only once. They share the audit database, the policy, the halt switch and Grafana:

- `halt` stops the tools of all of them. Stopping one session cancels only its own waiting requests; stopping the last one halts.
- Starting with a changed `policy` cancels the waiting requests of every session.
- A model that needs `sbx` to restart cannot be started while sandboxes are running.
- Two agents on the same folder with read and write can overwrite each other's work.

To reopen the agent during a session:

```sh
agentlab attach opencode   # the agent you started
```

**What stop does:** fetches the commits of a `--clone` session into your repository (the host's remote exists only while the sandbox runs), halts tool calls (or, with other sessions running, cancels this one's requests), stops the sandbox, collects the log, and stops Grafana after the last session. Sandboxes and Grafana data are kept. If Grafana's files cannot be prepared, `stop` still reads and shuts down its containers, by their Compose project name. If something cannot be stopped, it says so and exits with an error; run `agentlab stop` again. It also exits with an error if an added access could not be removed, or if `--remove` had to keep a sandbox.

**Before a clone is deleted** (`stop --remove`, `sandboxes rm` and `prune`, `uninstall`), its commits are fetched, and the sandbox is kept if it still has changed or new files, stashes or commits on no branch, or cannot be asked. `agentlab sandboxes rm --discard <name>` deletes it anyway. Files that Git ignores, other worktrees and files outside the clone are not looked at.

`attach` opens a running session only, not one that is stopping or whose start was interrupted.

### When a sandbox is reused

A sandbox's name is derived from the data folder and that agent's settings, including the shared folders, so each project has its own. The same settings reuse the same sandbox and its contents. Changing any setting, or using another `AGENTLAB_HOME`, creates a **new** sandbox, which asks the model question again. Old ones remain until you delete them: `agentlab sandboxes ls` lists them, `agentlab sandboxes rm <name>` deletes one, `agentlab sandboxes prune` deletes every one that no session and no settings use any more (it asks first; `--yes` skips the question), and `agentlab stop --all --remove` deletes all. Before deleting a sandbox that has a clone, each of these fetches its commits, and keeps it if that fails; to discard them on purpose, run `sbx rm --force <name>`, then `agentlab sandboxes rm <name>`. For a sandbox made by an earlier version from a `:clone` setting that has changed since, the clone cannot be traced: fetch from it yourself before deleting it.

Before a sandbox is used again, `run` compares it with the settings: its folders and whether it can write to them, its published ports, and the hosts it was allowed to reach. If it has more than they give, for instance a host opened with `sbx policy allow`, it is not used: the message lists each extra, with the command that removes it where there is one, or `agentlab sandboxes rm <name>`. Nothing is removed for you. It is also refused if `sbx` cannot be asked. Less access than the settings give is left as it is. `run` and `doctor` warn about global `sbx` allow rules, which open a host to every sandbox.

A sandbox whose creation was interrupted was never attached, so the next `run` deletes it and makes it again. A session interrupted while starting shows as `interrupted` in `status` and the full-screen interface: `agentlab stop` cleans it up. `agentlab sandboxes ls` shows whether each sandbox has the `current` image, an `older` one or a `custom` one.

### Agent images

After an agent's first sandbox, the lab records the version of its `sbx` kit, by digest, in `run/images.json`, and makes new sandboxes from that version with `--pull missing`: it comes from `sbx`'s cache, or is downloaded again if it was deleted there. Sandbox names do not depend on it. `agentlab update [agent]` makes a temporary sandbox from the newest kit (with an empty folder and no MCP server), records its version and deletes it; if that fails, the recorded version stays. A sandbox with a custom `image` is not affected. A recorded version older than 30 days is reported by `doctor` and the full-screen interface.

## 4. Configuration reference

`lab.json` is strictly validated: a missing or unknown field is an error. [Commented examples](../agentlab/examples/) explain each field.

`defaults` holds the sandbox fields shared by all agents, and `sandboxes.<agent>` only what differs. `policy.agents` may likewise list only the agents and modes that differ. When the lab saves the file (`config ask`, `config chat`, `setup`), it rewrites it in this short form. A version 2 file is converted at the first command and kept as `lab.json.v2`.

**Per-project settings** are in `~/.agentlab/projects/<name>-<hash>.json`, created by `agentlab project`: `{"project": "…", "defaults": {…}, "sandboxes": {…}}`, applied over `lab.json` when you run in that folder, then `--model` and `--network`. Only sandbox fields can be set there. The file is outside the project on purpose.

### When changes take effect

| Change | `config ask`, `config chat` | By hand, then `agentlab config apply` | By hand only |
|---|---|---|---|
| `policy` | Immediately | Immediately | Next start |
| `grafana` (except `enabled`) | Immediately | Immediately | Next start |
| `grafana.enabled`, `sandboxes` | Next start (a new sandbox) | Next start (a new sandbox) | Next start (a new sandbox) |
| `servers` | Not possible | Next start | Next start |

### `sandboxes.<claude|codex|opencode|shell|copilot|cursor>`

`shell`, `copilot` and `cursor` use their own account or no model: `engine` is `builtin`, `model` null and `host_services` empty, whatever `defaults` says, and `--model` does not apply. `kit_hosts` defaults to `keep` for Copilot and Cursor and `block` for the shell. `sbx` connects the lab's tools to every agent except Cursor, for which the lab writes `~/.cursor/mcp.json` inside the sandbox.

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
| `image` | null or an image reference | Container image instead of the agent's own; must contain the agent. [Guide](GUIDE.md#your-own-image) |
| `ports` | up to 8 ports, 1024 to 65535 | Sandbox ports published on `127.0.0.1` of your computer, with the same number |

`context_tokens` does not resize your model server; set the server's own context to match.

Hosted engines and the LLM gateway, their credentials and the `--model` and `--network` flags are described in the [guide](GUIDE.md#use-your-own-account-or-gateway). They send your prompts off your computer and may cost money.

### `policy`

| Field | Meaning |
|---|---|
| `version` | Always 2 |
| `tools` | Shared mode of every tool. `request_status` is required |
| `agents.<agent>.allow`, `.approval`, `.deny` | Tools whose mode differs for this agent |
| `approval_ttl_seconds` | 10–3600: how long a request, or an approved call not yet collected, waits |

### `servers`

`{"<name>": {"command": ["program", "argument", "..."]}}`. The program is a name found on `PATH` (`python3` is the Python running the lab), an absolute path or a `./` path; items starting with `./` are relative to the data folder. Or `{"<name>": {"url": "https://…"}}` for a remote server; plain `http` only to this machine, and no credentials in the URL. Up to 16 servers. Names use lowercase letters, digits and hyphens. See [section 7](#7-gateway-servers).

### `gateway`

`null`, or `{"url": "https://…", "wire": "openai" | "anthropic", "model": "…"}`: a company LLM gateway, used by `--model gateway`. Edited by hand only.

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

### Tools

Tools come from the servers in `lab.json` ([section 7](#7-gateway-servers)). One is built in: `request_status` (allow or deny) reports on a request and collects an approved call.

### How a mode is decided

1. A tool not in `policy.tools` is denied.
2. If the tool is in one of the agent's `allow`, `approval` or `deny` lists, that mode applies.
3. Otherwise the shared mode in `policy.tools` applies.

The agent's identity is set when the lab registers its sandbox, not by the agent.

Example: both OpenAlex tools ask for approval, except that Codex may not search.

```json
"tools":  {"request_status": "allow", "openalex__search_works": "approval", "openalex__get_work": "approval"},
"agents": {"codex": {"allow": [], "approval": [], "deny": ["openalex__search_works"]}}
```

### Approving

Answer in the `agentlab run` terminal, on the full-screen interface, or with commands in any terminal:

```sh
agentlab approve        # reopen the approvals view
agentlab status
agentlab approve <id>   # or deny <id>
```

The approvals view shows, for each waiting request, the agent, its folder, the tool, the full arguments and the time left, then asks:

```
Approve? [y = approve, n = deny, Enter = skip]
```

Only `y` approves. Keys typed before the question appeared are discarded. A skipped request stays pending until it expires, and can still be answered with `agentlab approve <id>`. The view ends when the session does; if a question is open at that moment, press Enter.

On the full-screen interface (`agentlab`), press `r`, or Enter on the request: a dialog shows the same information, and you answer `y` (approve), `n` (deny) or Esc (skip). Nothing opens by itself, and Skip has the focus. `y` and `n` are ignored for the first 0.8 seconds, so that keys typed earlier cannot decide. The other supervision screen is Grafana, which only reads; `agentlab status` lists recent events.

When a request first appears, the terminal rings its bell and shows a desktop notification with the agent, project and tool, never the arguments (`--no-notify` turns it off). It comes from a `run` or `approve` terminal, or from the full-screen interface while it is open (`--no-notify` does not apply there). If you closed all of them, nothing is notified until you open one again. macOS may ask once whether Terminal can send notifications; Linux needs a graphical session and `notify-send`.

The agent's call waits up to 45 seconds for your answer; if you approve in time, it runs and returns its result. Otherwise the agent gets a request ID, and an approved call runs when the same sandbox next calls `request_status` with it. It runs once. Up to 5 requests may be pending per agent.

A request not answered within `approval_ttl_seconds` expires. So does an approved gateway call that the agent does not collect in that time. Any policy change cancels waiting requests.

### Halt

```sh
agentlab halt
agentlab resume
```

Halt cancels waiting requests and refuses every tool call. It does not stop a sandbox, and a call already sent to a server cannot be recalled.

A call can wait behind another one for the same sandbox. Permission is therefore checked again at the moment it is sent: it is refused if the lab was halted, its session is stopping, the tool's mode no longer permits it, its request was cancelled, or its server is no longer the one in `lab.json`.

`agentlab stop` halts too, and the next start resumes automatically. A halt **you** made stays until you run `resume`, and `agentlab run` will refuse to start.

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
- As shipped, `defaults` sets `"block"`, which Claude Code, Codex and OpenCode use; Copilot and Cursor start with `"keep"` (they cannot work without the kit's hosts) and the shell with `"block"`. `"keep"` leaves the kit's hosts open.
- With a hosted engine, `"block"` leaves that provider's API and sign-in hosts open. It may break agent features that need other hosts.
- Blocks are applied just **after** a sandbox is created. During creation, Docker's startup steps can reach the kit's hosts for a few seconds. No agent is attached then.

A new `egress` entry applies to a **new** sandbox, not to a running one (the settings are part of a sandbox's identity, see [section 3](#when-a-sandbox-is-reused)). Inspect the rules with `sbx policy ls <sandbox>`, and the traffic with `sbx policy log <sandbox>`. How to open hosts and what that risks: [guide](GUIDE.md#give-an-agent-internet-access).

### Shared folders

Besides the current folder, `folders` entries share more: absolute paths ending in `:ro`, `:rw` or `:clone`. The [guide](GUIDE.md#share-a-folder) shows how to share one, what is refused (the refused list is there too) and the risk of `:rw`; [clones](GUIDE.md#work-on-a-clone) and the [scratch-folder setup](GUIDE.md#test-a-project-from-a-scratch-folder) have their own sections. The scratch folder that `sbx` needs when every share is `:ro` is in `~/.agentlab/run/workspaces/` and is not deleted by `agentlab stop --remove`.

Two entries may not overlap in a way that defeats one of them: a read-only folder inside a writable one (the agent can rename a folder above it and put its own in its place), or anything overlapping a clone. A writable folder inside a read-only one is allowed. This also applies to the current folder, which `run` adds to the list.

### Added while running

`agentlab grant folder|host` (buttons on the full-screen interface) uses `sbx mount` and `sbx policy allow network` on
the running sandbox. The addition is recorded in the session, not in the sandbox's settings, so the sandbox keeps its
name. It goes through the same checks as `folders` and `egress`; in addition, a clone, a folder that overlaps one the
sandbox has, and a host that a deny rule covers are refused. `sbx` itself keeps mounts and rules across a stop, so
`agentlab stop` takes each one back and keeps the session open until it has.
A folder can be added only while the sandbox runs, so open the agent first. They appear in Grafana, the audit log and
the session log. `--keep` also writes the entry to the project file. If you stop a sandbox with `sbx stop` instead,
it still has them until `agentlab stop`.

## 7. Gateway servers

The gateway puts any stdio MCP server under the lab's policy, approval and audit. A server whose code is in a folder an agent can see is refused, before it is run to list its tools.

> **Gateway servers run on your computer with your permissions, outside the sandbox.** An allowed or approved tool can do whatever that server can. Add only servers you trust.

### Adding one

The [guide](GUIDE.md#mcp-servers) describes the OpenAlex example server, the steps to add another, and a GitHub example. Tools are named `<server>__<tool>`, and an agent only sees tools that are not denied for it.

A running sandbox keeps the server program it started with. If that definition in `lab.json` is changed or removed and not reloaded (a failed reload, or `config apply` after a hand edit), its calls are refused until the session is stopped and started. Changing or removing a server in the full-screen interface also cancels its waiting requests. Changes inside the server's own code or secrets file are not detected.

### Secrets

`~/.agentlab/secrets/<server>.env` holds `KEY=value` lines and must be readable only by you (`chmod 600`). The server gets these plus a minimal environment (`PATH`, `HOME` and the like). Your shell's other variables are not passed on.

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
agentlab config ask "Deny Codex the OpenAlex search"
agentlab config ask "Raise the denied-calls alert to 5" --claude
```

It prints each change, marking those that alter access with `ACCESS`, and **saves only if you answer `y`**.

| Backend | Sends your request, settings and host facts to |
|---|---|
| Local model (default) | llama.cpp on your computer (not Ollama) |
| `--claude` | Anthropic, through your `claude` login, with all tools disabled |

A change of engine or model that would send prompts and project data outside this computer (a hosted engine, the gateway, a `:cloud` model) counts as an access change, and is said to be one. `ask`, `config chat` and `setup` save only if `lab.json` has not changed since they read it, and put it back if the permissions cannot be applied.

`agentlab config ask` cannot see or set server commands, folder paths, images or ports. Proposals are recorded in the audit log, whether or not you accept them.

### Conversation

```sh
agentlab config chat [--project] [--claude]
```

An assistant, primed with `agentlab/briefing.md` (concepts, rules, interview questions, recipes; a test fails if it misses a setting), asks what you want to set up, then replies with changes. Each model reply must be JSON `{"say", "changes", "done"}`; anything else is refused and retried once. At most 20 turns and 4,000 characters per message. The changes go through the same validation as a hand edit (`settings.validate`; for `--project`, each agent's box as `run` would build it). Unlike `config ask`, it may propose `folders`, `image` and `ports`, because you confirm **each access change on its own**; ordinary changes are confirmed together. The model cannot touch `servers` or `gateway`. Saved to `lab.json` (a changed file during the conversation aborts) or, with `--project`, to this folder's project file. The audit log records the proposal and the accepted changes, not the conversation. `--claude` asks before sending anything.

`agentlab config apply` pushes a hand-edited `lab.json` to the running lab: permissions and Grafana. A policy change cancels waiting requests.

## 9. Monitoring

Grafana: `http://127.0.0.1:3001`, user `admin`, password in `~/.agentlab/grafana-password`. `agentlab run` opens the Agent Lab dashboard in your browser; sign in once and let the browser remember. With several sessions, choose sandboxes with the **Sandbox** selector at the top; approval and tool-call panels cover all sessions. Grafana only reads: it shows how many requests wait, and you answer in the approvals view. It shows no arguments or request IDs.

**Panels:** Sandbox, Published ports, Blocked destinations, Pending decisions, Data in and out, Requests per destination, Allowed destinations, Blocked attempts, Allowed outbound rules, Published ports (into the sandbox), Listening inside the sandbox, Shared folders, Tool calls by tool, Firing alerts.

**Where the network data comes from.** While a session runs, its `agentlab/netwatch.py` writes `state/network/<sandbox>.json` in the data folder every 5 seconds, and the exporter reads them all:

| Data | Source |
|---|---|
| Destinations, counts, last seen | `sbx policy log` |
| Outbound rules, without the blocked ones | `sbx policy ls` |
| Published ports | `sbx port ls` |
| Shared folders | the session record |
| Bytes, listening ports | `/proc/net` read with `sbx exec` |

`sbx exec` would start a stopped sandbox, so it is used only while the sandbox runs, and `stop` ends the collector before stopping it. If the agent exits between that check and the command, the sandbox runs again until `agentlab stop`. Bytes and listening ports come from inside the VM and can be falsified by an agent with root there. Request contents, URLs and per-destination volume are not recorded. Counts run from when the sandbox was created. At most 50 hosts per verdict are listed; the rest are summed as `other`.

| Alert | Fires when |
|---|---|
| `AgentLabExporterUnavailable` | Metrics cannot be scraped for 30 s |
| `AgentLabDatabaseUnavailable` | The audit database cannot be read for 30 s |
| `AgentLabApprovalWaiting` | A request is near expiry |
| `AgentLabPolicyErrors` | More than `denied_calls` refused or failed calls in the window |
| `AgentLabPortPublished` | A port is published into the sandbox that `ports` does not list |
| `AgentLabNetworkCollectorStale` | No observation for more than a minute |

Alerts appear in Grafana; nothing is sent anywhere.

Network metrics also carry `sandbox`, `agent` and `where` (the selector's name for the sandbox). **Metrics** (prefix `agentlab_`): `database_available`, `halted`, `policy_revision`, `pending_approvals`, `oldest_pending_seconds`, `approval_ttl_seconds`, `mcp_calls_total{tool,result}`, `session_events_total{outcome}`, `unclosed_sessions`, `approval_outcomes{decision}`, `last_event_timestamp_seconds`, `sandbox_running`, `sandbox_bytes_total{direction}`, `network_requests{host,verdict}`, `network_last_seen_seconds{host,verdict}`, `allow_rule{resource}`, `published_port`, `sandbox_listening_port{address,port}`, `shared_folder{path,access}`, `network_sample_timestamp_seconds`, `network_source_failed{source}`.

The exporter and Prometheus are on a private Compose network. Grafana is also on a second network so its port can be published, which gives it outbound access.

## 10. Logs and data

### Session log

`agentlab stop` writes `logs/<session-id>/`:

- `summary.md`: access granted, event counts, approvals, configuration changes, alerts, network hosts, errors, and any source that could not be read.
- `session.jsonl`: one record per line with `time`, `source` (`audit`, `network`, `alert`, `container`) and details.

Network records come from `sbx` and are cumulative for a reused sandbox. Logs contain tool arguments and your assistant requests, so treat them as private. They do not contain chat text or commands run inside the VMs.

### Where data lives

All but the last two are in `~/.agentlab/`.

| Location | Contents |
|---|---|
| `lab.json` | Configuration |
| `projects/` | Per-folder settings made by `agentlab project` |
| `state/lab.sqlite` | Policy, halt state, requests, audit events |
| `state/network/` | What each running session's collector last saw |
| `run/` | Running sessions, rendered Grafana files, known sandboxes, scratch folders |
| `logs/` | Session logs |
| `secrets/` | Gateway server secrets |
| `grafana-password` | Grafana password |
| Docker volumes `agentlab-observability_*` | Grafana and Prometheus data. Another data folder has its own, named `agentlab-observability-<8 characters>_*` |
| `sbx` | Sandboxes, their rules, MCP registrations, model settings |

Two data folders can run Grafana at the same time if their `grafana.port` differ. Files here are replaced in one step, so an interrupted write leaves the old one. The audit history is never deleted by the lab.

To reset the audit history, stop the lab and delete `~/.agentlab/state/`. Session logs are kept.

## 11. Security model and limits

**Protections**

- Each agent runs in its own VM, with no host folder unless you share one.
- Tools are denied unless listed; refusals are recorded.
- Approvals are typed in a terminal on your computer. There is no network approval interface, and agents have no approval tool.
- Agents cannot reach Grafana through `egress`, which refuses local addresses.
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

**Verified live** (macOS, `sbx` 0.57.0, dates in December 2026):

- OpenCode with a local model (devstral through llama.cpp) called the OpenAlex tool through the gateway. An approval 10 s after the request returned the result directly; an approval 55 s after returned a pending id, and the agent's `request_status` call then collected the result. Both are in the session log. The model took 15 to 20 s to issue the call, so it adds to the wait.
- Shared folders: `--ro` (reads work, writes fail with "Read-only file system"), `:clone` (commits come back at `stop`, the working tree is untouched), a read-only project with a scratch folder for `shell`, `opencode`, `claude` and `codex` sandboxes.
- Network: an unlisted host is refused; an `egress` entry opens its host in a new sandbox, and removing it closes it again.
- Published ports (and the alert for one not in `lab.json`), a custom image, and `config chat` with a local model on five scenarios.

**Not verified:** Claude Code, Codex, Copilot and Cursor calling a tool in a real session, and how long each waits (Copilot's and Cursor's connection was checked in their sandboxes, without signing in); the GitHub server; gateway servers over HTTP (tested against a local test server only); a web-fetch server. Linux: unit tests only. The [manual test plan](MANUAL_TESTS.md) lists what to run by hand.

## 12. Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| Anything at start | `agentlab doctor` |
| `Cannot share the current folder` | Run from a project folder, or add `--no-folder` |
| `opencode mcp list` shows no server just after start | Ask again after a few seconds |
| Agent says OpenAlex (or another tool's service) is not reachable | It probably fetched the URL, which is blocked. Name the tool in your prompt, e.g. `openalex__search_works`; do not add the host to `egress`. To open other hosts on purpose: [Give an agent internet access](GUIDE.md#give-an-agent-internet-access) |
| `model '…' is not served at …` | Start the model server, or change `model` |
| `Disable SSH forwarding…` | Run the two commands in section 2 |
| `The lab was halted by hand` | `agentlab resume` |
| `… is already running here` | `agentlab attach <agent>`, or `agentlab stop` |
| `Several sessions are running and none is for this folder` | Run `stop` from a project's folder, or add `--all` |
| `A stop did not finish` | `agentlab stop --all` |
| `This model needs sbx to restart` | Stop the running sandboxes (`agentlab stop --all`, `sbx stop`) and run again |
| `Grafana is not published on …` | The port is taken; change `grafana.port`. Do not type the password there |
| Grafana rejects the password | The data volume keeps the first password. Delete the volume (`docker volume rm agentlab-observability_grafana-data`, with the lab stopped) or put the first password back in `grafana-password` |
| `Shared folder is not an existing absolute directory` | Fix or remove the entry; every command that reads `lab.json` fails until you do |
| `This folder may not be shared` | See the refused list in the [guide](GUIDE.md#share-a-folder) |
| Codex or OpenCode warns about missing OpenAI credentials | Shown at creation. Whether it matters with a local model is not verified |
| A gateway tool is missing | Check it is in `policy.tools` and not denied; look for `server_failed` in `agentlab status` |
| `IsADirectoryError` naming a path under `run/monitoring/` | Docker leaves an empty folder where a mounted file has disappeared. `run` and `stop` now replace it. If the folder is not empty, or your version is older: `docker compose -p agentlab-observability down`, delete `~/.agentlab/run/monitoring` (under `AGENTLAB_HOME` if set), then `agentlab stop`. The Docker data volumes are kept |
| Grafana did not open | Open `http://127.0.0.1:3001/d/agentlab-supervision` yourself |
| An `egress` entry has no effect | It applies to a new sandbox: `agentlab stop`, then `agentlab run` ([guide](GUIDE.md#give-an-agent-internet-access)) |
| `mount policy denied`, or an allowed host still refused | `sbx` can get stuck once: `sbx daemon restart` (it stops all sandboxes), then run again |
| A clone's commits are missing | Only committed work is fetched, at `agentlab stop` ([guide](GUIDE.md#work-on-a-clone)) |
| An approved call never ran | You answered after the 45 seconds it waits: the agent has to call `request_status` with its ID |
| Running an agent with `sbx exec` ignores the lab's model and is blocked from the agent's own | Start the agent with `agentlab attach`, or `sbx run --name <sandbox> --provider … --model …`, which select the model |

## 13. Uninstalling

```sh
agentlab uninstall
```

It lists what it will do and asks once (`--yes` skips the question). Then it stops every session, deletes the lab's sandboxes and the work inside them (after fetching the commits of clones; a clone that cannot be fetched is kept), deletes the Grafana and Prometheus Docker volumes (**shared by every data folder**) and removes from `sbx`'s `model.providers` only the entries whose name starts with `agentlab-`. Other providers stay. Anything that fails is listed and the command exits with an error.

It does not touch settings that other tools may use, nor your data folder. It prints what is left for you to run:

```sh
sbx settings unset feature.model
sbx settings unset model.server.enabled
sbx daemon restart
pip uninstall agentlab
rm -r ~/.agentlab        # settings, logs, secrets, audit database
```

## 14. Developer guide

| File | Role |
|---|---|
| `agentlab/cli.py` | The `agentlab` command: its arguments and subcommands |
| `agentlab/tui.py` | The full-screen interface (needs Textual); slow actions run the command as a child process |
| `agentlab/guided.py`, `agentlab/tui_guided.py` | The guided mode: what its choices come to, and its screens |
| `agentlab/logo.py` | The octopus as pixels, drawn with text characters |
| `agentlab/tui_access.py`, `agentlab/tui_widgets.py` | The interface's screens for access, servers and project settings, and shared pieces |
| `agentlab/grants.py` | Folders and websites added to a running sandbox |
| `agentlab/session.py` | Start, stop, attach, grant and revoke |
| `agentlab/configure.py` | `config apply`, `config ask` and the `config chat` conversation |
| `agentlab/sessionlog.py` | Collects and writes the session log |
| `agentlab/netwatch.py` | Ports and traffic of each sandbox, for Grafana |
| `agentlab/settings.py` | `lab.json` schema, validation, diff |
| `agentlab/sandboxes.py` | All `sbx` commands: routing, creation, network, folders |
| `agentlab/lab.py` | Policy, approvals, audit database, MCP server |
| `agentlab/gateway.py` | MCP client for upstream servers |
| `agentlab/assistant.py` | LLM proposals and the chat turn; reads `briefing.md` |
| `agentlab/briefing.md` | What the configuration assistant is told: concepts, rules, interview, recipes. Keep it in step with the settings (a test checks) |
| `agentlab/paths.py` | Code and data locations, first-run setup |
| `agentlab/desktop.py` | Opening a terminal window and the browser, and desktop notifications, on macOS and Linux |
| `agentlab/wizard.py` | `agentlab setup`: choosing the model |
| `agentlab/reconcile.py` | Compares an existing sandbox with its settings before it is used again |
| `agentlab/images.py` | Which version of each agent's kit new sandboxes use |
| `agentlab/doctor.py` | `agentlab doctor` (also warns about an untested `sbx` version) |
| `agentlab/default-lab.json` | Settings of a new data folder |
| `agentlab/examples/` | Examples of `lab.json` and project files, each described by the `// key: value` lines at its top; tests check that they stay valid |
| `agentlab/tui_examples.py` | Their catalogue in the full-screen interface |
| `agentlab/servers/openalex.py` | Example gateway server (OpenAlex) |
| `agentlab/monitoring/` | Compose stack, exporter, Grafana and alert templates |
| `tests/` | Offline tests and their read/write gateway server; no sandboxes, containers or models touched |

```sh
python3 -m unittest discover tests
```

The tests of the full-screen interface (`tests/test_tui.py`) are mostly skipped without Textual: install with `pip install -e '.[tui]'` to run them all.

`python3 tests/live_smoke.py` runs a live check in a temporary `shell` sandbox: network refusal, tool reload and approvals. It uses a copy of the lab and removes the sandbox afterwards.

`.github/workflows/tests.yml` runs `ruff check .` (real errors only: syntax, unused and undefined names; the rules are in `pyproject.toml`) and the unit tests on Ubuntu and macOS once the repository is on GitHub. See also [CONTRIBUTING](../CONTRIBUTING.md) and [SECURITY](../SECURITY.md). The version number is in `agentlab/__init__.py` only.

**Changing things**

- **A setting:** add it to `agentlab/settings.py` validation and `agentlab/default-lab.json`; add dropdown values to `CHOICES`. If it widens access, include it in `settings.sensitive()`.
- **A tool:** add it as a gateway server.
- **A panel or alert:** edit the files in `agentlab/monitoring/`. `render.py` expects the template values `[5m]`, `* 0.6)` and `[5m])) > 2`.
- **The MCP server's arguments:** raise `REGISTRATION` in `agentlab/sandboxes.py` so sandboxes are recreated.
