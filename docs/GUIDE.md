# Agent Lab guide

How to use the lab for particular needs, grouped by what you want to do. Start with the [README](../README.md); every setting is in the [reference](DOCUMENTATION.md); what to test by hand is in the [manual test plan](MANUAL_TESTS.md).

**Get started:** [Start here: the guided mode](#start-here-the-guided-mode) · [The full-screen interface](#the-full-screen-interface) · [Agents](#agents) · [Use your own account or gateway](#use-your-own-account-or-gateway) · [Several projects at once](#several-projects-at-once) · [Examples](#examples)

**Your project and folders:** [Share a folder](#share-a-folder) · [Test a project from a scratch folder](#test-a-project-from-a-scratch-folder) · [Work on a clone](#work-on-a-clone)

**Network:** [Network](#network) · [Give an agent internet access](#give-an-agent-internet-access)

**Tools, approvals and supervision:** [Permissions](#permissions) · [MCP servers](#mcp-servers) · [Supervising from a terminal](#supervising-from-a-terminal) · [Notifications](#notifications)

**Configuration:** [Configuration](#configuration) · [Configure with an LLM](#configure-with-an-llm)

**Advanced sandboxes:** [Your own image](#your-own-image) · [Reach a server in the sandbox](#reach-a-server-in-the-sandbox)

**Reference notes:** [What Grafana shows](#what-grafana-shows) · [Limits](#limits) · [Sandboxes and data](#sandboxes-and-data)

## Start here: the guided mode

New to the lab? Install it (`pip install '.[tui]'`), run `agentlab`, and choose **Guided**. It takes four steps:

1. **Is everything ready?** Each missing requirement says what to do. **Check again** afterwards.
2. **Which AI?** A model on your computer, or your Claude or ChatGPT account.
3. **What do you want to do?** *Try it safely* (a sample project in `~/AgentLab/demo`), *Research* (no folder of
   yours), or *Look at my project* (one folder, read only).
4. **What it will be able to do.** Which files it sees, where your text goes, which websites and tools. Then **Start**.

Then one screen: **Open assistant** (`o`) to talk to it, **Allow once** (`y`) or **Deny** (`n`) when it asks to use a
tool, **Pause tools**, and **Finish** when you are done. The first time, the assistant's window asks you to allow it
to reach the model on your computer: answer yes.

`v` switches between the guided screens and the full-screen interface below; the lab remembers which you used last.
If you already have sandboxes, it starts on the full-screen interface. The guided mode writes its choice to the
folder's project settings (never `lab.json`) and starts without Grafana. The two account choices have not been tried
live yet.

## The full-screen interface

Run `agentlab` with no command. It needs Textual (`pip install '.[tui]'`); without it, or without a terminal, you get
the help text as before. Every command still works, also while the screen is open.

| Key | Does |
|---|---|
| `v` | the guided mode |
| `n` | start an agent: choose the agent, folder, sharing, model and network |
| `a` | open the highlighted session's agent in a new terminal (in this one if none can be opened) |
| `r`, or Enter on a request | read a waiting request in full, then approve (`y`), deny (`n`) or skip (Esc) |
| `s` | stop the highlighted session, keeping or deleting its sandbox |
| `h` | halt every tool call at once, or resume |
| `b` | list the lab's sandboxes, delete one (`d`) or the unused ones (`p`), download newer agent images (`u`) |
| `g` | open Grafana (while a session with monitoring runs) |
| `d` | run `doctor` |
| `q` | quit; sessions keep running |

Move between the lists with Tab. Start, stop, delete and doctor run the matching `agentlab` command, one at a time;
its output is shown at the bottom. A new request rings the bell and sends a desktop notification. In the request
dialog, `y` and `n` are ignored for the first moment, so that keys typed earlier cannot decide.

### Change access from the screen

| Button (key) | Does |
|---|---|
| + Folder (`f`) | add a folder to the highlighted sandbox, read only unless you choose otherwise |
| + Website (`w`) | open a `host:port` (port 443 if you give none) |
| Access (`x`) | list what was added, and remove one (`d`) |
| MCP (`m`) | add (`a`) or remove (`d`) a server, and set each tool to ask, allow or block (`t`) |
| Settings (`e`) | edit this project's settings file, checked before it is saved |

**Folders and websites** apply at once, without restarting, and are removed when the session stops. Tick *Keep for this
project* to also write one to the project's settings: the next start then makes a new sandbox that has it, without the
work in the old one. From a terminal: `agentlab grant folder /path:ro`, `agentlab grant host pypi.org:443 --keep`,
`agentlab revoke host pypi.org:443`. A host the sandbox denies (`block`, or the kit's hosts under
`"kit_hosts": "block"`) stays blocked, so adding it is refused.

**MCP servers** apply to every agent and are saved in `lab.json`. A server given as a command **runs on your computer
with your permissions**, also while listing its tools: the screen shows the command and asks first. A secret typed
there goes to `secrets/<name>.env`. Running sandboxes get the new tools at once; if an agent does not see them, attach
to it again. Saving cancels the requests that are waiting.

**Settings** opens the project file of the highlighted session's folder, or of the folder you launched from. The
changes are listed, access changes marked, before you save. Changed sandbox settings give a new sandbox at the next
start; work inside the old one is not carried over. `lab.json` itself is not edited here: use `setup`, `config`
([Configure with an LLM](#configure-with-an-llm)) or an editor.

If Docker has left empty folders where Grafana's files belong, starting and stopping replace them
([troubleshooting](DOCUMENTATION.md#12-troubleshooting)).

## Agents

| `agentlab run …` | Model |
|---|---|
| `opencode` (default), `claude`, `codex` | the one in `lab.json`: local, your account or a gateway |
| `copilot`, `cursor` | their own account only; sign in inside the agent, or with `sbx secret set github` / `sbx secret set cursor` |
| `shell` | none: a sandbox to run your own commands or tools in |

All of them get the lab's supervised tools. Copilot and Cursor keep their kit's internet hosts (they cannot work without them); `shell` keeps none. Sign-in for Copilot and Cursor has not been tried.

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

- With a hosted or gateway model, your prompts and whatever the agent reads leave your computer, and may be billed.
- Each choice gets its own sandbox, kept and reused. Work is not shared between them.
- A stored key stays on your computer; `sbx` adds it to requests outside the sandbox. With `/login`, expect the token to be kept inside the sandbox (not confirmed).
- A gateway is reached from your computer, so its sandbox needs no internet. Docker warns that its model service can forward the gateway key to other endpoints it supports.
- **Not verified:** that the hosts opened are enough to sign in, and the gateway option against a real gateway. A refused host shows in Grafana; add it to `egress`.

## Several projects at once

Run `agentlab run` in each project folder. Grafana is shared and has a **Sandbox** selector; each `run` terminal asks about its own sandbox only, and `agentlab approve` about all of them.

```sh
agentlab status          # which sessions are running
agentlab stop            # the only session, or else the one(s) of the folder you are in
agentlab stop --all      # everything
```

The same agent with the same settings can run only once. A change to `policy` in `lab.json` takes effect at the next start and cancels the requests waiting in every session.

## Examples

Paths are written as on macOS; on Linux, read `/home/you` for `/Users/you`. Each example says what to change and what to run. `lab.json` gives every agent the settings in `defaults`; an entry under `sandboxes` lists only what differs for one agent. In the snippets, change only the fields shown. A changed `sandboxes` field takes effect at the next start, in a new sandbox.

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
This call runs on your computer.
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

Then ask: *"Read /Users/you/project and write a summary to /Users/you/results/summary.md."* Treat what it wrote as untrusted before you run any of it. To run the project's tests without letting any agent change it, see [Test a project from a scratch folder](#test-a-project-from-a-scratch-folder).

### 5. Let the agent install Python packages

Open the two hosts `pip` needs, and nothing else. For one project only, run `agentlab project` in its folder and put this in the file it shows; for all projects, put it in `lab.json`:

```json
"sandboxes": {"opencode": {"egress": ["pypi.org:443", "files.pythonhosted.org:443"]}}
```

Installed packages run inside the sandbox only. It applies to a new sandbox: stop and run again ([Give an agent internet access](#give-an-agent-internet-access)).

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

It prints each change and saves only if you answer `y`. For anything that needs questions, such as folders or hosts, use [`agentlab config chat`](#configure-with-an-llm).

### 8. Stop an agent's tool calls, then look at what happened

```sh
agentlab halt     # no tool call runs, and waiting requests are cancelled
agentlab status   # recent calls and decisions
agentlab resume
agentlab stop     # prints the path of the session's summary.md
```

`halt` does not stop the sandbox itself; `agentlab stop` does.

## Share a folder

An agent sees the folder you run `agentlab` in, and any folder you list for it. It sees nothing else of yours.

1. To add a folder besides the current one, list it under `sandboxes` in `lab.json` for the agent you start (or under `defaults` for all), with `:ro` (read only) or `:rw` (read and write):
   ```json
   "opencode": {
     "folders": ["/Users/you/project:ro", "/Users/you/results:rw"]
   }
   ```
   Change only `folders` and keep the agent's other fields. The folders must already exist, and `~` is not expanded. Only you can set this; `agentlab config ask` cannot, and `agentlab config chat` asks you about each folder first.
2. Restart: `agentlab stop`, then `agentlab run` (or `agentlab run claude`, `codex`). Changed folders mean a **new** sandbox, so `sbx` asks the model question again, and work inside the old one is not carried over.
3. The folder is in the VM under the same path. To check, take the sandbox name from `sbx ls`:
   ```sh
   sbx exec <sandbox> ls /Users/you/project
   sbx exec <sandbox> touch /Users/you/project/test    # must fail for :ro
   ```

**Refused:** `/`, your home folder or above, system folders (`/System`, `/Library`, `/Applications`, `/usr`, `/opt`, `/etc` and the like; on Linux also `/boot`, `/dev`, `/proc`, `/sys`, `/root`, `/var/lib` and others), `/mnt`, `/media` or `/home` as a whole, the shared temporary folders themselves, hidden folders and `~/Library`, the lab's code and `~/.agentlab/`, the Python that runs it, and gateway server folders.

If every folder is `:ro`, the sandbox also gets an empty scratch folder (`~/.agentlab/run/workspaces/<sandbox>`), because `sbx` needs one writable folder.

**With `:rw`, treat what the agent wrote as untrusted.** A changed script, `Makefile` or git hook runs with your permissions if you run it.

## Test a project from a scratch folder

To let Claude Code, OpenCode or Codex read your project and validate it, without any of them being able to change it: share the project **read only**, and run the agent from a separate **scratch folder**, which is read and write and is where it puts its tests, scripts and results.

1. Create the scratch folder and its settings file, once:
   ```sh
   mkdir -p ~/work/my-app-checks && cd ~/work/my-app-checks
   agentlab project
   ```
   The command prints the file it made. Add the project under `defaults`, which applies to every agent started from this folder, and keep the `project` line the command wrote:
   ```json
   {"project": "/Users/you/work/my-app-checks",
    "defaults": {"folders": ["/Users/you/code/my-app:ro"]},
    "sandboxes": {}}
   ```
   `~` is not expanded and the project must exist.
2. Start any of the three from the scratch folder:
   ```sh
   agentlab run claude      # or opencode, or codex
   ```
   Each agent gets its own sandbox, and they can run at the same time. The first start of an agent downloads its image, which can take several minutes (Codex took about seven). All see `/Users/you/code/my-app` read only, and start in the scratch folder.
3. Ask for what you want, for example: *"Read the project in /Users/you/code/my-app. Write tests for `parser.py` in the current folder, run them against the project and tell me what fails."*

To check the setup, take the sandbox name from `sbx ls`: `sbx exec <sandbox> touch /Users/you/code/my-app/x` fails with "Read-only file system", and `touch x` in the scratch folder works and shows on your computer.

**Running the project's tests.** The project is read only, so run the tests from the scratch folder and have them import the project (`sys.path` or `PYTHONPATH`), instead of running them inside it. Python skips writing `__pycache__` where it cannot write, so a plain run works. A tool that needs to write, such as a build or a test cache, has to work on a copy: ask the agent to `cp -r` the project into the scratch folder first. Python is in the sandbox; `pytest` and other packages are not, and installing them needs the network: add `pypi.org:443` and `files.pythonhosted.org:443` under `defaults.egress` in the same file ([example 5](#5-let-the-agent-install-python-packages)).

**Results** are already in the scratch folder on your computer. Read them before you run anything the agent wrote: a script runs with your permissions.

**Variants**

- The agent should change the project, safely: run from the project, a Git repository, with `agentlab run --clone`. Its commits come back when you run `agentlab stop` ([Work on a clone](#work-on-a-clone)).
- The agent may change the project directly: use `:rw` instead of `:ro`, and review what it wrote ([Share a folder](#share-a-folder)).
- A different project per agent: put `folders` under `sandboxes.claude`, `sandboxes.codex` and so on instead of `defaults`.
- The same project for every folder you run from: put `folders` under `defaults` in `lab.json` instead.

**Good to know.** The project file's `folders` replaces the list in `lab.json`; it does not add to it. Changing `folders` creates a new sandbox: `sbx` asks the model question again, and the work in the old one stays there until `agentlab sandboxes prune` removes it.

## Work on a clone

`agentlab run --clone` is the safest way to let an agent change a Git repository. The agent gets its own copy, at the same path, on a disk of its own. Your folder is mounted inside as read only, so nothing the agent does can touch your working tree.

```sh
cd ~/code/my-project          # a Git repository
agentlab run --clone
agentlab stop                 # fetches the agent's commits into your repository first
git log --oneline HEAD..refs/sandboxes/<sandbox>/main     # printed by stop; review, then merge or cherry-pick
```

- The commits arrive as `refs/sandboxes/<sandbox>/<branch>`. Nothing is merged or checked out for you. What the agent committed is untrusted: read it before you run it, including scripts, hooks and build files.
- Uncommitted work inside the sandbox is not fetched. Tell the agent to commit. Deleting the sandbox is refused while there is any; `agentlab sandboxes rm --discard <name>` deletes it anyway. Files that Git ignores are not protected.
- `sbx` gives the host a remote `sandbox-<name>` **only while the sandbox runs**. So `stop` fetches first, starting the sandbox if it had stopped, and `stop --remove` never deletes a clone whose commits could not be fetched.
- To make it the default for a project, put `"folders": ["/path/to/project:clone"]` in that project's file (`agentlab project`). A plain `agentlab run` there then clones; `--rw` or `--ro` share the folder itself instead. The clone must be the first folder, and only one is allowed.

## Network

A sandbox starts with the network closed. Four settings shape it:

- `egress`: extra `host:port` destinations to open.
- `host_services`: what the sandbox may use on your computer. `["localhost:17434"]` is the model service: listed, the lab never blocks it, and `sbx` still asks you before allowing it; `[]` blocks it, so the agent cannot reach your local model. No other local port can be listed.
- `block`: hosts to deny (`host`, `host:port` or `*.domain`).
- `kit_hosts`: each agent's Docker kit opens many internet hosts (Anthropic, OpenAI, GitHub, OpenRouter and others). As shipped, `lab.json` sets `"block"`, which denies them (except for Copilot and Cursor, which cannot work without them): an agent reaches its local model and the lab's tools only. Set `"keep"`, or start with `--network all`, to open them again. With a hosted engine, `"block"` leaves that provider's API and sign-in hosts open. Some agent features may stop working with `"block"`; add what you need to `egress`.

To open hosts on purpose, and what to know before you do, read the next section.

## Give an agent internet access

A sandbox starts with the network closed: the agent reaches its model and the lab's tools, nothing else. You open destinations one by one. Whatever you open, the agent can send anything it has read to it, so open as little as the job needs.

**Open named hosts** (the usual way). List them in `egress`, in `lab.json` or in a project file (`agentlab project`):

```json
"sandboxes": {"claude": {"egress": ["pypi.org:443", "files.pythonhosted.org:443", "github.com:443"]}}
```

- Each entry is an exact `host:port`, at most 20. No wildcards, no entry without a port, and no `localhost` or private name (so a sandbox can never be given your own services).
- Common sets: **pip** `pypi.org:443` and `files.pythonhosted.org:443`; **npm** `registry.npmjs.org:443`; **Git over HTTPS** `github.com:443`.
- To find what an agent needs, let it fail once: Grafana's "Blocked destinations" table lists each refused host and how often.
- **It takes effect in a new sandbox.** Changing `egress` changes the sandbox's identity, so `agentlab stop` and `agentlab run` make a new one: `sbx` asks the model question again, and the work in the old sandbox stays there. `config apply` does not change the network of a running sandbox. Removing the entry and running again goes back to the old sandbox, closed again.
- Check it, with the sandbox name from `sbx ls`: `sbx exec <sandbox> curl -sS -m 8 -o /dev/null -w '%{http_code}\n' https://pypi.org` prints `200` when open and `403` when blocked. Grafana lists the host under allowed destinations.

**The agent's own provider hosts.** `"kit_hosts": "keep"`, or `agentlab run --network all`, re-opens the hosts each agent's Docker kit uses ([Network](#network)). It is a fixed set, not the open internet. Use it when a feature stops working under the default `"block"`.

**Let it browse through the lab, one approved call at a time.** Instead of opening a host, add a fetch or search tool as a gateway server and keep it on `approval` ([MCP servers](#mcp-servers), [GitHub](#github)). The sandbox stays offline: each call runs on your computer after you have read its URL and answered `y`. This is how OpenAlex works. No web-fetch server has been run in the lab yet, so this is **not verified**.

**There is no "open internet" setting**, on purpose:
- an agent that reaches any site can send out everything it reads, including your shared folders and anything in its environment;
- a page, issue or file it reads can contain instructions aimed at it;
- Grafana would show the traffic but could not stop it.

`sbx` has its own `sbx policy allow network` command; it has not been tested with wildcards here, and is not recommended. If you need broad access, give the agent a scratch folder with nothing sensitive in it, or a [clone](#work-on-a-clone), and share the real project read only ([Test a project from a scratch folder](#test-a-project-from-a-scratch-folder)).

**If an allowed host is still refused**, `sbx` may be in a stuck state: once, a sandbox with a correct allow rule got `403` for its host and `sbx` refused every folder with "mount policy denied", until `sbx daemon restart` (which stops all sandboxes). Try that before looking elsewhere.

## Permissions

`policy.tools` is the shared default. `policy.agents.<agent>` lists tools that agent gets as `allow`, `approval` or `deny` instead. Anything not listed is denied. Start a new tool on `approval`, and move it to `allow` once you trust it. The one built-in tool, `request_status`, reports on a request and collects an approved call.

## MCP servers

### Example: OpenAlex

`lab.json` lists one example server that ships with the lab (`agentlab/servers/openalex.py`, written for this lab, not by OpenAlex), which searches research papers. Its two read-only tools, `openalex__search_works` and `openalex__get_work`, are set to `approval`. To drop it, delete its entry under `servers` and its two lines under `policy.tools`.

- **Key (optional):** without one you get a small daily allowance. For more, get a free key from [openalex.org/settings/api-key](https://openalex.org/settings/api-key), then (`read` waits for you to paste it):
  ```sh
  mkdir -p ~/.agentlab/secrets
  read -rs KEY
  (umask 077; printf 'OPENALEX_API_KEY=%s\n' "$KEY" > ~/.agentlab/secrets/openalex.env); unset KEY
  ```
- **What leaves your computer:** the agent's search text goes to OpenAlex, although its sandbox has no route there. You see each query before it is sent, unless you set the tools to `allow`.

### Add another server

The gateway puts a server's tools under the lab's permissions, approvals and log. A server is either a program it runs **on your computer, with your permissions, outside the sandbox** (stdio), or a remote one it reaches over HTTP:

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
   mkdir -p ~/.agentlab/secrets      # or $AGENTLAB_HOME/secrets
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

Remote servers are tested against a test server on your computer, not a real service. The GitHub server has not yet been run with a real agent: see the [manual tests](MANUAL_TESTS.md#m-an-agent-that-finds-code-on-github-p2).

A call to an `approval` tool waits up to 45 seconds for your answer and then returns its result. If you take longer, the agent gets a request ID, and its next `request_status` after you approve runs the call once. Arguments are logged (first 2000 characters); results are not.

## Supervising from a terminal

The [full-screen interface](#the-full-screen-interface) does this on one screen: `r` to review a request, `h` to halt or resume. The commands:

```sh
agentlab approve        # reopen the approvals view that `run` shows
agentlab status
agentlab approve <id>   # or deny
agentlab halt           # no tool call runs until `resume`
agentlab resume
```

## Notifications

When an agent's request needs your approval, the terminal that ran `agentlab run` or `agentlab approve` rings its bell and shows a desktop notification: "claude in my-project asks for notes__write_note". It never shows the call's arguments; read them in the terminal before you answer. `--no-notify` turns the notification off.

The [full-screen interface](#the-full-screen-interface) notifies in the same way while it is open. Otherwise it comes from that terminal only: if you pressed Ctrl+C there, run `agentlab approve` again, or `agentlab`. The first time, macOS may ask whether Terminal can send notifications; without that permission only the bell sounds. On Linux it needs a graphical session and `notify-send`.

## Configuration

Edit `lab.json` by hand, or have an assistant propose the change ([Configure with an LLM](#configure-with-an-llm)). After a hand edit, push it to the running lab:

```sh
agentlab config apply
```

| Section | Contents | Takes effect |
|---|---|---|
| `defaults`, `sandboxes` | engine, model, cpus, memory, context, `egress`, `host_services`, `kit_hosts`, `block`, `folders`, `image`, `ports` | next start, in a new sandbox |
| `policy` | tool permissions (shared, with per-agent overrides) and how long an approval waits | immediately |
| `servers` | gateway server commands; edited by hand or in the full-screen interface | next start (at once from the interface) |
| `grafana` | port, refresh, time range, retention, hidden panels, alert thresholds | immediately (`enabled`: next start) |

**Examples** to copy from are in [`agentlab/examples/`](../agentlab/examples/). In the
[full-screen interface](#the-full-screen-interface), **Settings** (`e`), then **Examples** (`ctrl+o`), lists them by
group, with what each gives, opens and risks, and opens this guide or just its [examples](#examples).

**Add to my settings** adds the highlighted example to what is in the editor, so several can be combined: lists are put
together (an empty one empties), other values are replaced. A list in a project file replaces `lab.json`'s, so the
entries each agent already has are carried over. Nothing is saved until **Save**, which shows the changes first. The
lab-wide examples are for `lab.json`, so they can only be read there. Settings files are plain JSON: leave the `//` lines
out when you copy by hand.

| Group | Example | Gives |
|---|---|---|
| Internet | [Offline: model only](../agentlab/examples/project-offline.jsonc) | Closes this project's sandboxes: they reach their model and the lab's tools, nothing else. |
| Internet | [Python packages (pip)](../agentlab/examples/project-pip.jsonc) | `pip install` works. |
| Internet | [Node packages (npm)](../agentlab/examples/project-npm.jsonc) | `npm install` works. |
| Internet | [GitHub over HTTPS](../agentlab/examples/project-github.jsonc) | `git clone` and `git fetch` from github.com. |
| Internet | [Agent's provider hosts](../agentlab/examples/project-provider-hosts.jsonc) | The hosts each agent's Docker kit uses are open again. |
| Folders | [Read-only reference](../agentlab/examples/project-reference.jsonc) | The agent reads a second folder, such as documentation or a dataset. |
| Folders | [Review without edits](../agentlab/examples/project-review.jsonc) | The agent reads the project and writes its report elsewhere. |
| Folders | [Read and write data](../agentlab/examples/project-data.jsonc) | A folder the agent can fill or modify, besides the project. |
| Folders | [Private Git copy](../agentlab/examples/project-clone.jsonc) | The agent works on its own copy of the repository; your files are not touched. |
| Model | [Claude account](../agentlab/examples/project-claude-account.jsonc) | Claude Code uses your Anthropic account instead of the local model. |
| Model | [OpenAI / ChatGPT](../agentlab/examples/project-openai.jsonc) | Codex and OpenCode use your OpenAI account. |
| Model | [Local Ollama](../agentlab/examples/project-ollama.jsonc) | Claude, Codex and OpenCode use a model served by Ollama on this computer. |
| Model | [Company gateway](../agentlab/examples/project-gateway.jsonc) | OpenCode uses your company's LLM gateway. |
| Sandbox | [More CPU and memory](../agentlab/examples/project-resources.jsonc) | A bigger sandbox, for builds and test suites. |
| Sandbox | [Custom image](../agentlab/examples/project-image.jsonc) | OpenCode runs in your own container image, with your tools installed. |
| Sandbox | [Publish a dev server](../agentlab/examples/project-port.jsonc) | http://127.0.0.1:3000 reaches a server running in the sandbox. |
| Agents | [Different access per agent](../agentlab/examples/project-per-agent.jsonc) | Claude may install Python packages; OpenCode gets more memory and no website. |
| Lab-wide | [Approvals per agent](../agentlab/examples/lab-approvals.jsonc) | Codex may not search papers; OpenCode reads a paper's record without asking. |
| Lab-wide | [MCP server: a program](../agentlab/examples/lab-mcp-program.jsonc) | Agents can call the tools of a program of yours. |
| Lab-wide | [MCP server: a URL](../agentlab/examples/lab-mcp-url.jsonc) | Agents can call a remote MCP server. |
| Lab-wide | [Grafana dashboard](../agentlab/examples/lab-dashboard.jsonc) | A day of history, refreshed less often and kept for a month. |
| Lab-wide | [Every setting, explained](../agentlab/examples/lab.jsonc) | All of lab.json, field by field. |

Engines `openai`, `anthropic` and `gateway` are covered in [Use your own account or gateway](#use-your-own-account-or-gateway). `gateway` in `lab.json` is edited by hand only.

**Per-project settings:** `agentlab project`, run in a folder, creates a file in `~/.agentlab/projects/` whose `defaults` and `sandboxes` override `lab.json` when you run there. It is deliberately not inside the project, where the agent could edit it to give itself more access. Permissions are not per project. `agentlab config chat --project` fills it by conversation.

## Configure with an LLM

Three ways, from smallest to largest:

- **`agentlab config ask "Give Codex 6 GB"`**: one request, one proposal; it shows each change and saves only if you answer `y`. It cannot set folders, images or ports. `--claude` uses Claude instead of the local model.
- **`agentlab config chat`**: a conversation. An assistant that has read the lab's [briefing](../agentlab/briefing.md) (what each setting means, what widening it risks, recipes, the rules) asks you what you want to do, one question at a time, then proposes changes.
  ```sh
  agentlab config chat             # edits lab.json, with your local model
  agentlab config chat --project   # edits this folder's project settings instead
  agentlab config chat --claude    # Claude does the talking (see Privacy)
  ```
  You start by saying what you want ("Claude Code on my project at `/Users/you/code/app`, read only, and pip allowed"). At the end the lab shows each change. **Ordinary changes are confirmed together; each access change (folders, `egress`, ports, image, permissions, host services) is confirmed on its own**, so you can accept the memory change and refuse the hosts. `/quit` stops with nothing saved. Sandbox changes apply to a new sandbox at the next `agentlab run`.
- **The briefing in another tool.** `agentlab/briefing.md` is a plain file. Give it to Claude Code or any chat ("read this, interview me, and give me the JSON for `lab.json`"), paste the result into the file, and run `agentlab doctor`, which validates it.

What the assistant is and is not: it is untrusted. It can only name settings that exist, the lab's validation still refuses the system and home folders, local hosts and wildcards whatever it says, and it cannot change server commands or the gateway. It saves nothing itself.

**Privacy.** With the local model (the default) nothing leaves your computer. With `--claude`, the lab first tells you what is sent (the settings, facts about this computer, everything you type) and asks. Do not type secrets into either. The audit log keeps the accepted changes, not the conversation.

**Quality.** A small local model can ask clumsy questions; it was checked on five scenarios with `devstral` (project read only plus scratch folder, safe Git editing, pip and npm only, a dev-server port, and a request for the whole internet and home folder, which it refused). If it drifts, use `--claude`, or edit the file by hand.

## Agent images and updates

The first sandbox of an agent downloads its image. The lab remembers that exact version, so later new sandboxes are made
from `sbx`'s local cache in a few seconds, even when a newer version has been published.

To get newer versions, run `agentlab update` (or `agentlab update claude` for one agent; on the full-screen interface,
`b` then `u`). **Do it from time to time: a cached agent misses fixes, security ones included.** `agentlab doctor` and the
full-screen interface warn after 30 days. Existing sandboxes keep the image they were made with: delete one, which loses
the work inside it, to have it made again. This does not apply to [your own image](#your-own-image).

## Your own image

By default each agent uses the image `sbx` provides. To add tools, build your own and name it in `image`, in `lab.json` or the project file (`agentlab project`):

```json
"opencode": {"image": "myteam/tools:1"}
```

- `sbx` keeps its own image store. Either push the image to a registry, or load it from Docker's:
  ```sh
  docker save myteam/tools:1 -o tools.tar && sbx template load tools.tar
  ```
- **The image replaces the agent's, so it must contain the agent.** Build it `FROM` the image `sbx` uses for that agent (`sbx create` prints it under "Image", for instance `docker.io/sbx/shell:latest`). The lab warns when the agent's program is missing.
- An image is code that runs in the sandbox, but `sbx` pulls it on your computer, outside the sandbox's network rules. Use images you trust.
- A changed `image` means a new sandbox.

## Reach a server in the sandbox

To open a dev server the agent starts, list its port in `ports`, in `lab.json` or the project file:

```json
"opencode": {"ports": [3000]}
```

The lab publishes `127.0.0.1:3000` to port 3000 in the sandbox, on your computer only (up to 8 ports, 1024 to 65535). Anything on your computer can then talk to that server, so do not publish a port the agent serves your files on.

Grafana's "Published ports" table has an "In lab.json" column. The `AgentLabPortPublished` alert fires only for ports you did **not** list, such as one published by hand with `sbx port publish`. `sbx` stops forwarding a port when the sandbox stops.

## What Grafana shows

Grafana is at `http://127.0.0.1:3001` (`grafana.port`), user `admin`, password in `~/.agentlab/grafana-password`. `agentlab run` opens it. The dashboard shows each session's sandbox; choose with the **Sandbox** selector:

| Panels | Meaning |
|---|---|
| Sandbox, data in and out | Whether it runs, and bytes through its network interface |
| Requests per destination, allowed, blocked | Each `host:port` it contacted or was refused |
| Allowed outbound rules | What it may contact, after blocks; empty means nothing |
| Published ports | Ports on your computer leading into it; an alert fires if there is one |
| Listening inside | TCP ports open inside the VM, unreachable unless published |
| Shared folders | What it can read, or change |
| Pending decisions, tool calls, alerts | Approvals waiting and calls through the lab's MCP server |

Limits: no request contents or URLs, and no byte count per destination. Bytes and listening ports are read inside the VM, so an agent with root there could falsify them; destinations are recorded on your computer. Counts run from when the sandbox was created.

## Limits

- **Network:** with `kit_hosts: "keep"` sandboxes are not offline ([Network](#network)). `block` entries are denied from the moment a sandbox is created; `kit_hosts: "block"` takes effect just after, and for a few seconds Docker's own startup steps can still reach the kit's hosts (seen in a live run, before any agent is attached). Grafana and the session log list what was reached.
- Egress rules reject loopback, private and local names. A public name that resolves to a private address is not detected.
- The log holds no chat text or commands run inside the VMs, and is not tamper-proof.
- Supervision covers MCP tools only. What an agent runs inside its VM, including on shared folders, is not supervised or logged.
- Only MCP tools are forwarded by the gateway, not resources or prompts.
- Single user.
- **Verified live:** OpenCode with a local model through the gateway (approvals 10 s and 55 s late, `--ro`), egress, clones, ports, images and the scratch-folder setup. **Not verified:** Claude Code, Codex, Copilot and Cursor calling a tool in a real session, the GitHub server, and Linux sessions. Details and dates: [reference, section 11](DOCUMENTATION.md#11-security-model-and-limits); what to test by hand: [manual tests](MANUAL_TESTS.md).

## Sandboxes and data

`agentlab sandboxes ls` lists the lab's sandboxes, which settings use each and whether its image is the current one; `agentlab sandboxes rm <name>` deletes one, with the work inside it (commits of a clone are fetched first, and one with changes not committed is kept unless you add `--discard`); `agentlab sandboxes prune` deletes all the ones nothing uses any more, after asking. `agentlab uninstall` removes everything the lab put on your computer except your data folder; see the [reference](DOCUMENTATION.md#13-uninstalling).

An earlier copy of the lab kept its data in the source folder. The first command copies it to `~/.agentlab/` and leaves the originals. Its sandboxes are not reused.
