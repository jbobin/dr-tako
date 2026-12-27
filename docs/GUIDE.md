# Dr.Tako guide

How to do each task. Installing is in the [README](../README.md); every command and setting is in the
[reference](DOCUMENTATION.md).

| You want to | Go to |
|---|---|
| Try it without reading further | [Start here](#start-here-the-guided-mode) |
| Run everything from one screen | [The full-screen interface](#the-full-screen-interface) |
| Copy a ready-made setup | [Examples](#examples) |
| Give an agent your files | [Your files](#your-files) |
| Let it reach a website, or reach its server | [Network](#network) |
| Use your Claude, OpenAI or company account | [Models and accounts](#models-and-accounts) |
| Add tools, and decide what needs approval | [Tools and approvals](#tools-and-approvals) |
| Change settings | [Configuration](#configuration) |
| Manage sandboxes and images | [Sandboxes and images](#sandboxes-and-images) |

## Start here: the guided mode

Run `dr-tako` and choose **Guided**. Four steps:

1. **Is everything ready?** Each missing requirement says what to do. **Check again** afterwards.
2. **Which AI?** A model on your computer, or your Claude or ChatGPT account.
3. **What do you want to do?** ([below](#ready-made-scenarios))
4. **What it will be able to do:** which files it sees, where your text goes, which websites and tools. Then **Start**.

One screen follows:

| Button (key) | Does |
|---|---|
| Open assistant (`o`) | talk to it. The first time, it asks you to let it reach the model on your computer: answer yes |
| Allow once (`y`), Deny (`n`) | answer when it asks to use a tool |
| Technical details | read exactly what it asks |
| What it can reach (the list) | see and change its folders, websites and tools ([below](#change-what-it-can-reach)) |
| Pause tools | refuse every tool call until you resume |
| New task, Finish | start something else; stop the assistant and keep its workspace |
| Quit (`q`) | close the screen. The assistant keeps running |

`v` switches to the full-screen interface and back; the lab remembers which you used. If you already have sandboxes,
it starts on the full-screen one. The wizard saves its choice in that folder's project settings and starts without
Grafana. It has started real sandboxes, but opening the assistant and getting an answer from it has not been tried, nor
have the two account choices.

### Ready-made scenarios

| Scenario | Files | Websites | Tools (each asks you) |
|---|---|---|---|
| Try it safely | a fresh sample project in `~/Dr-Tako/demo`, read and write | none | those in `lab.json`, except GitHub and added ones |
| Research and bibliography | `~/Dr-Tako/research`, read and write | none | OpenAlex, arXiv, BibTeX, references and citations |
| Look at my project | your folder, read only | none | those in `lab.json`, except GitHub and added ones |
| Work on my project | your folder, read only, or read and write if you allow it; a work folder, read and write, if you give one | none; Debian, PyPI, crates.io, GitHub if ticked | those in `lab.json`, except added ones; your GitHub, if ticked |
| Work on a copy of my project | its own copy of your Git repository; your folder, read only | none; GitHub if ticked | those in `lab.json`, except added ones; your GitHub, if ticked |
| Python project | your folder, read and write | Debian, `dhi.io`, PyPI; GitHub if ticked | your GitHub, if ticked |
| Rust project | your folder, read and write | Debian, `dhi.io`, crates.io; GitHub if ticked | your GitHub, if ticked |
| Analyse private data | your data read only, `~/Dr-Tako/results` read and write | none | none; **local model only** |

Each scenario sets all of its folders, websites and tools, so nothing is left over from an earlier one on the same
folder. **Remove** and **Change** then work as [below](#change-what-it-can-reach).

**Python and Rust**, also when ticked for *Work on my project*. The workspace starts without Python, Cargo or a C compiler. Ask the assistant first:

```sh
sudo apt-get update && sudo apt-get install -y python3-venv    # Python: then python3 -m venv .venv
sudo apt-get update && sudo apt-get install -y cargo           # Rust
```

`apt-get update` reports an error for one blocked repository; the install still works. A new workspace starts without
them again. This was tried with the OpenCode image only.

**Your project and a folder for tests.** *Work on my project* takes a folder already on your computer, a Git repository or
not. The work folder is optional, and is made if only its last part is missing. It may be inside the project, but not
the project itself nor a folder that holds it. If the project is read only, ask the assistant to copy it into the work
folder before it runs the tests: many write beside the code. The preview gives the sentence to say.

**A repository that is only on GitHub.** For *Work on a copy of my project*, give its address and a new or empty folder.
**Next** downloads it into exactly that folder, before the preview, and it stays there if you go back. A folder that
already holds this repository is used as it is, not updated. The download uses your own git and its credentials, which
the assistant does not get: for a private repository, `git clone` must work in your terminal without a question.

**GitHub**, for work on your project or a copy, Python or Rust, two tick boxes about what the assistant itself may reach:

- *Read public repositories* opens `github.com`: clone and fetch. If `sbx` holds a GitHub key (`sbx secret ls`), the
  assistant could also push without asking; the preview warns you.
- *My repositories, asking me each time* runs GitHub's [tool server](#github) on your computer (Docker). The first time,
  the terminal asks for a token, without showing it, and keeps it in `~/.dr-tako/secrets/github.env`. Deleting and
  merging are blocked. This has not been tried with a real token.

**Bibliography.** The services limit requests made without a key: OpenAlex and Semantic Scholar may answer 429. Keys go
in [`secrets/`](#mcp-servers) (`OPENALEX_API_KEY` in `openalex.env`, `SEMANTIC_SCHOLAR_API_KEY` in `bibliography.env`).

**What you confirm is what starts.** The preview names the tools that run without asking and any host `sbx`'s own global
rules open. If a setting changes before **Start**, nothing starts and the preview is shown again. The choice is saved
for the folder only once the assistant has started. A second demo starts from a fresh sample: the earlier folder is
moved to `~/Dr-Tako/demo-<date>`, where *Look at my project* can open it.

**Added tool servers** (bibliography, GitHub) go to `lab.json` at **Start**, marked `"opt_in": true`: only sandboxes whose
`servers` setting names them get them, so your other projects are not affected.

### Change what it can reach

While the assistant runs, the screen lists the folders, websites and tools it has, under **What it can reach**. A
waiting question takes the list's place until you answer it.

| Button | Does | Lasts |
|---|---|---|
| + Folder, + Website | add one, after telling you what it opens. A folder needs the assistant's window open | until Finish |
| Remove | take back one you added | now |
| Change, on a tool | ask me, allow without asking, or block, for this assistant only | kept in `lab.json` |
| Change, on your project | read only, or read and write. The assistant restarts in another workspace: the conversation is not carried over, and the current workspace comes back if you switch back | until changed again |
| Tool servers | add or remove an MCP server, for every assistant ([MCP servers](#mcp-servers)) | kept in `lab.json` |

## The full-screen interface

Run `dr-tako` and choose **Expert**, or press `v` on a guided screen. Without Textual or a terminal you get the help
text. Every command still works while it is open.

| Key | Does |
|---|---|
| `n` | start an agent: choose agent, folder, sharing, model and network |
| `a` | open the highlighted session's agent |
| `r`, or Enter on a request | read a waiting request, then approve (`y`), deny (`n`) or skip (Esc) |
| `s` | stop the session, keeping or deleting its sandbox |
| `h` | halt every tool call, or resume |
| `b` | sandboxes: delete one (`d`) or the unused ones (`p`), download newer images (`u`) |
| `g`, `d` | open Grafana; run `doctor` |
| `v`, `q` | guided mode; quit (sessions keep running) |

Tab moves between the lists. Long operations run one at a time and show their output at the bottom. A new request
rings the bell and sends a notification.

### Change access from the screen

| Button (key) | Does |
|---|---|
| + Folder (`f`) | add a folder to the highlighted sandbox, read only unless you choose otherwise |
| + Website (`w`) | open a `host:port` (port 443 if you give none) |
| Access (`x`) | everything the sandbox can reach, by its exact rules; remove what was added (`d`) |
| MCP (`m`) | add (`a`) or remove (`d`) a server, and set each tool to ask, allow or block (`t`) |
| Settings (`e`) | edit this project's settings file, checked before it is saved |

- **Folders and websites** apply at once and are removed when the session stops. Tick *Keep for this project* to also
  save one in the settings: the next start then makes a new sandbox with it. From a terminal:
  `dr-tako grant folder /path:ro`, `dr-tako grant host pypi.org:443 --keep`, `dr-tako revoke host pypi.org:443`.
  A host that your settings deny stays blocked.
- **MCP servers** apply to every agent and are saved in `lab.json`. A server given as a command **runs on your computer
  with your permissions**, also while its tools are listed: the screen shows it and asks first.
- **Settings** edits the project file of the highlighted session's folder, or of the folder you launched from, and
  lists the changes before saving. `lab.json` is not edited here ([Configuration](#configuration)).

## Examples

Paths are written as on macOS. `lab.json` gives every agent the settings in `defaults`; an entry under `sandboxes`
lists only what differs for one agent. A changed `sandboxes` field takes effect at the next start, in a new sandbox.

### 1. Search papers with a local model, with no internet in the sandbox

This is `lab.json` as shipped. Run `dr-tako run` and ask: *"Use openalex__search_works to find papers on sparse blind
source separation."* The terminal shows:

```
opencode asks for openalex__search_works  (id 883d76046a6459f2, expires in 299s)
{
  "query": "sparse blind source separation"
}
This call runs on your computer.
Approve? [y = approve, n = deny, Enter = skip]
```

Answer `y` and the result goes back to the agent. If you answer after 45 seconds, tell it: *"Call request_status with
that id."*

### 2. Use Claude Code or Codex with your account

```sh
dr-tako run claude --model anthropic        # then /login inside Claude Code
sbx secret set openai --oauth               # once, for a ChatGPT account
dr-tako run codex --model openai
```

See [Models and accounts](#models-and-accounts) for API keys and gateways.

### 3. Review a project without letting the agent change it

Share the project read only, with a second folder for what it writes. Under `sandboxes`:

```json
"opencode": {"folders": ["/Users/you/results:rw"]}
```

```sh
mkdir -p /Users/you/results
cd /Users/you/project
dr-tako run --ro
```

The agent starts in an empty folder with links to both.
Ask: *"Read /Users/you/project and write a summary to /Users/you/results/summary.md."* To run its tests too, see
[Test a project from a scratch folder](#test-a-project-from-a-scratch-folder).

### 4. Let the agent install Python packages

The sandbox has no Python: open Debian's and Docker's package hosts to install it, and the two hosts `pip` needs, in
`lab.json` or in the file `dr-tako project` shows:

```json
"sandboxes": {"opencode": {"egress": ["deb.debian.org:80", "dhi.io:80", "pypi.org:443", "files.pythonhosted.org:443"]}}
```

Then ask the agent to run `sudo apt-get update && sudo apt-get install -y python3-venv` ([Python and
Rust](#ready-made-scenarios)).

Stop and run again: it applies to a new sandbox. See [Network](#network) before opening more.

### 5. Give agents different permissions

Let OpenCode read a paper's record without asking, and forbid Codex to search. Under `policy`:

```json
"agents": {
  "codex":    {"deny": ["openalex__search_works"]},
  "opencode": {"allow": ["openalex__get_work"]}
}
```

`dr-tako config apply` pushes it to the running lab.

### 6. Change a setting by asking

```sh
dr-tako config ask "Give OpenCode 8 GB of memory and make approvals wait 10 minutes"
```

It prints each change and saves only if you answer `y`.

### 7. Stop an agent's tool calls, then look at what happened

```sh
dr-tako halt      # no tool call runs, and waiting requests are cancelled
dr-tako status    # recent calls and decisions
dr-tako resume
dr-tako stop      # prints the path of the session's summary.md
```

`halt` does not stop the sandbox; `stop` does.

## Your files

An agent sees the folder you run `dr-tako` in and the folders you list for it, nothing else of yours.

| Choose | The agent | Flag |
|---|---|---|
| Read and write (default) | changes your files | `--rw` |
| Read only | reads them | `--ro` |
| Clone | changes its own copy of a Git repository; you fetch its commits | `--clone` |
| Nothing | sees none of the current folder | `--no-folder` |

**With read and write, treat what the agent wrote as untrusted.** A changed script, `Makefile` or Git hook runs with
your permissions if you run it.

The agent can also change the repository's `.git/config` and hooks, and Git may then run a program of its choice at your
next `git status`. `stop` compares them with what they were at the start and lists what changed, by the agent or by
you: read that before you use Git there. It looks at the shared folder and the repositories directly inside it, not
deeper, and not at files the configuration includes. `--clone` avoids the question.

### Share a folder

1. List it under `sandboxes.<agent>.folders` in `lab.json` (or under `defaults` for all agents), ending in `:ro` or
   `:rw`:
   ```json
   "opencode": {"folders": ["/Users/you/project:ro", "/Users/you/results:rw"]}
   ```
   The folders must exist, and `~` is not expanded.
2. `dr-tako stop`, then `dr-tako run`. Changed folders mean a **new** sandbox: `sbx` asks the model question again,
   and work inside the old one is not carried over.
3. The folder appears in the sandbox at the same path.

When the project (or else the first folder listed) is read only, the agent starts in an empty folder of the lab's.
Each shared folder is linked there, those added with + Folder too, and a `CLAUDE.md` / `AGENTS.md` note says where they
are and to follow the project's own instructions. With a read and write project or a clone, the agent starts in it.

System folders, your home folder, hidden folders and the lab's own files are [refused](DOCUMENTATION.md#shared-folders).

### Test a project from a scratch folder

The agent reads your project but cannot change it, and writes its tests and results somewhere else.

1. Create the scratch folder and its settings, once:
   ```sh
   mkdir -p ~/work/my-app-checks && cd ~/work/my-app-checks
   dr-tako project
   ```
   In the file it names, add the project under `defaults` and keep the `project` line:
   ```json
   {"project": "/Users/you/work/my-app-checks",
    "defaults": {"folders": ["/Users/you/code/my-app:ro"]},
    "sandboxes": {}}
   ```
2. Start any agent from the scratch folder: `dr-tako run claude` (or `codex`, `opencode`). The first start of an
   agent downloads its image, which can take several minutes.
3. Ask, for example: *"Read the project in /Users/you/code/my-app. Write tests for `parser.py` in the current folder,
   run them against the project and tell me what fails."*

To run the project's tests, have them import it from the scratch folder (`PYTHONPATH`). A tool that must write next to
the sources needs a copy: ask the agent to `cp -r` the project first. `pytest` and other packages are not in the
sandbox; installing them needs [`pip` hosts](#4-let-the-agent-install-python-packages).

A project file's `folders` **replaces** the list in `lab.json`. Put it under `sandboxes.<agent>` to give each agent a
different project.

### Work on a clone

The safest way to let an agent change a Git repository. It works on its own copy at the same path; your folder is
mounted read only.
The agent cannot change it, but it can **read all of it**, including untracked and ignored files such as `.env`.

```sh
cd ~/code/my-project
dr-tako run --clone
dr-tako stop                   # fetches the agent's commits into your repository first
git log --oneline HEAD..refs/sandboxes/<sandbox>/main     # printed by stop; review, then merge or cherry-pick
```

- Commits arrive as `refs/sandboxes/<sandbox>/<branch>`. Nothing is merged for you. Read them before you run them.
- **Tell the agent to commit:** uncommitted work is not fetched. A sandbox that still has changed files, stashes or
  commits on no branch is not deleted; `dr-tako sandboxes rm --discard <name>` deletes it anyway. Files that Git
  ignores are not protected.
- Commits are fetched by `dr-tako stop`, not by `sbx stop`.
- A reused sandbox keeps its old clone: commits you made since it was created are not in it until you run
  `dr-tako git sync` ([below](#review-and-take-over-the-agents-work)).
- Run `--clone` from the repository's top folder. A subfolder, a Git worktree or a submodule is refused.
- To clone by default, put `"folders": ["/path/to/project:clone"]` in the project file. The clone must be the first
  folder, and only one is allowed.

### Review and take over the agent's work

`dr-tako git`, run in your repository, works with a clone while its session runs or after it. You drive each step; the
agent gets no new tool or credential. Add `--sandbox <name>` if several sandboxes have a clone of the repository.

| Command | Does |
|---|---|
| `dr-tako git status` | the agent's commits that are not in your branch, its uncommitted files, how far it is behind you |
| `dr-tako git diff` | those commits, as one diff; `--from BRANCH` for another of its branches |
| `dr-tako git diff --uncommitted` | what it has not committed, without touching its branch |
| `dr-tako git commit -m "..."` | commits that uncommitted work in the clone, with your name: exactly what `diff --uncommitted` showed |
| `dr-tako git apply` | merges the commits you were shown into your branch; `--pick` cherry-picks, `--branch NAME` only makes a branch |
| `dr-tako git sync` | brings your new commits into the clone, as a fast-forward; `--merge` if the agent has commits of its own |
| `dr-tako git push` | pushes the commits you were shown to `dr-tako/<sandbox>` on `origin`, never forced, never to the default branch; `--pr` then opens a pull request with `gh` |
| `dr-tako git discard` | drops it from the clone; a copy stays under `refs/dr-tako/` in your repository |

Files that can run code later (hooks, CI workflows, `Makefile`, `package.json`, any program) are marked, and so are those that
instruct or start a coding agent on your computer (`CLAUDE.md`, `AGENTS.md`, `.mcp.json`, `.cursor/`). Control
characters in what the agent wrote are shown, not obeyed.

On the full-screen interface, **Git** (`c`) shows the same, with buttons for each step. In the guided mode, after
*Work on a copy of my project*, **Review the changes in its copy** lists what the assistant changed and offers **Keep** (commit what it had not,
then merge) or **Throw away** (put its copy back where your branch is; a copy of its work stays under `refs/dr-tako/`).

`apply` needs a repository without uncommitted changes and runs no Git hook. A conflict leaves your branch as it was and
prints the command to do it by hand, which does run your hooks.

## Your skills

Name a folder that holds skills, each in its own subfolder with a `SKILL.md`, and `run` copies them into the sandbox
of Claude Code, Codex or OpenCode:

```sh
dr-tako run claude --skills ~/my-skills      # this run; ~/.claude/skills works too
```

To have them at every start, set it once in `lab.json` (`defaults` for all agents, `sandboxes.<agent>` for one) or in a
project's settings. The flag wins over the setting.

```jsonc
"sandboxes": {"claude": {"skills": "~/my-skills"}}
```

- They are copies, made again at each `run`: change your folder, then stop and run. The sandbox and its work are kept.
  A skill you removed from the folder is removed from the sandbox; skills the agent has of its own are left alone.
- **The agent can read every file copied, and may send it to its model provider.** Hidden files are not copied. A link
  inside a skill is refused; a skill folder that is itself a link is followed.
- Claude Code gets them in `~/.claude/skills`, Codex and OpenCode in `~/.agents/skills`. Codex needs `name` and
  `description` at the top of `SKILL.md`.

## Network

A sandbox starts with the network closed: the agent reaches its model and the lab's tools, nothing else. Whatever you
open, the agent can send anything it has read to it, so open as little as the job needs.

| Setting | Does |
|---|---|
| `egress` | opens extra `host:port` destinations |
| `block` | denies hosts (`host`, `host:port` or `*.domain`) |
| `kit_hosts` | `"block"` (as shipped) denies the many hosts each agent's Docker kit opens; `"keep"` or `--network all` opens them. Copilot and Cursor keep them |
| `host_services` | `["localhost:17434"]` is your local model service; `[]` blocks it |

### Give an agent internet access

```json
"sandboxes": {"claude": {"egress": ["pypi.org:443", "files.pythonhosted.org:443", "github.com:443"]}}
```

- Each entry is an exact `host:port`, at most 20: no wildcards, no `localhost` or private names.
- Common sets: **pip** `pypi.org:443`, `files.pythonhosted.org:443`; **npm** `registry.npmjs.org:443`; **Git**
  `github.com:443`.
- To find what an agent needs, let it fail once: Grafana's "Blocked destinations" lists each refused host.
- **It applies to a new sandbox:** `dr-tako stop`, then `dr-tako run`. To open a host on a running one, use
  [+ Website](#change-access-from-the-screen) or `dr-tako grant host`.
- Do not use `sbx policy allow`: `run` refuses a sandbox that has more access than your settings give, and warns about
  global allow rules.
- Check it: `sbx exec <sandbox> curl -sS -m 8 -o /dev/null -w '%{http_code}\n' https://pypi.org` prints `200` when open
  and `403` when blocked.

**To let it browse one approved call at a time**, keep the sandbox offline and add a fetch or search tool as an
[MCP server](#mcp-servers) on `approval`: you read each URL before it runs on your computer. This is how OpenAlex works;
no general web-fetch server has been tried.

**There is no "open internet" setting**, on purpose: such an agent can send out everything it reads, and a page it
reads can give it instructions.

### Reach a server in the sandbox

List the port the agent's server uses:

```json
"opencode": {"ports": [3000]}
```

`127.0.0.1:3000` on your computer then reaches it (up to 8 ports, 1024 to 65535). Anything on your computer can talk to
it, so do not publish a server that serves your files.

## Models and accounts

`lab.json` uses your local model. These change it for one session:

```sh
dr-tako run claude --model anthropic               # only Anthropic's API and sign-in hosts are opened
dr-tako run codex  --model openai                  # OpenAI, likewise
dr-tako run claude --model gateway                 # your company's LLM gateway
dr-tako run codex  --model openai --network all    # also the agent kit's other hosts
dr-tako run opencode --model own                   # OpenCode's own models and providers
```

Claude Code can use `anthropic`, Codex `openai`, OpenCode either. Set up the credential once; the lab never reads it.

| You have | Do this |
|---|---|
| Anthropic API key | `sbx secret set anthropic` |
| Claude Pro or Max account | type `/login` inside Claude Code |
| OpenAI API key | `sbx secret set openai` |
| ChatGPT account | `sbx secret set openai --oauth` |
| Gateway key | choose the gateway in `dr-tako` (below); each address has its own key, and `dr-tako doctor` gives the `sbx secret set` command |

**Your company's gateway:** in `dr-tako`, choose **My organisation's AI gateway** (guided, step 2) or the model
`gateway` (expert screen, `n`). A form asks for its address, model name and API, filled with what you gave last time. If
`sbx` holds no key for it, `sbx` then asks you for the key in the terminal; Dr.Tako never sees it. The form saves to
`lab.json`, which you can also write yourself:

```json
"gateway": {"url": "https://llm.example.com/v1", "wire": "openai", "model": "your-model"}
```

`wire` is the API the gateway speaks, `openai` or `anthropic`; `url` is its base address, without `/chat/completions`
or `/messages`.

**OpenCode's own models:** choose **OpenCode's own models** (guided, step 2), the model `own` (expert screen) or
`--model own`. Dr.Tako sets no model: pick one inside with `/models`, or add a provider with `/connect`. For this, **all
the hosts of OpenCode's kit are opened**, about 30, among them GitHub, npm and several AI providers: what the agent reads
can leave through any of them, and a key `sbx` holds for one of them (such as `anthropic`) is usable there. For OpenCode
Zen alone, set `engine` to `builtin`, `model` to `null`, `host_services` to `[]`, `kit_hosts` to `block` and `egress` to
`["opencode.ai:443"]` under `sandboxes.opencode`.

- With a hosted or gateway model, your prompts and what the agent reads leave your computer, and may be billed.
- Each choice has its own sandbox. Work is not shared between them.
- A stored key stays on your computer. With `/login`, expect the token to be kept in the sandbox (not confirmed).
- `copilot` and `cursor` use their own account (`sbx secret set github`, `sbx secret set cursor`, or sign in inside).
  `shell` has no model: a sandbox for your own commands.
- **Not verified:** that the opened hosts are enough to sign in, Copilot and Cursor sign-in, and a real gateway. A
  refused host shows in Grafana; add it to `egress`.

## Tools and approvals

Agents get tools from the MCP servers in `lab.json`. Each tool is `allow`, `approval` (you decide each call) or denied.

### MCP servers

`lab.json` ships with one example, `openalex`, which searches research papers (`dr_tako/servers/openalex.py`, written
for this lab). Its two tools are on `approval`; the agent's search text goes to OpenAlex once you approve. It works
without a key; for a bigger allowance, get a [free key](https://openalex.org/settings/api-key):

```sh
mkdir -p ~/.dr-tako/secrets
read -rs KEY      # paste the key
(umask 077; printf 'OPENALEX_API_KEY=%s\n' "$KEY" > ~/.dr-tako/secrets/openalex.env); unset KEY
```

**Add a server** from the screen (`m`), or by hand:

1. Add it under `servers` in `lab.json`. A remote one:
   ```json
   "servers": {"docs": {"url": "https://mcp.example.com/mcp"}}
   ```
   A program, which **runs on your computer with your permissions**:
   `{"command": ["program", "argument"]}`. The program is a name on `PATH`, an absolute path, or `./…` relative to
   `~/.dr-tako/`.
2. Put its key in `~/.dr-tako/secrets/<name>.env` (`KEY=value`, `chmod 600`). For a remote server's bearer token the
   key is `MCP_TOKEN`; OAuth sign-in is not supported.
3. List its tools: `dr-tako tools <name>`.
4. Add those you want to `policy.tools` as `<name>__<tool>`. Unlisted tools are denied.
5. `dr-tako stop`, then `dr-tako run`.

What servers return (abstracts, issues, files) is written by other people and may contain instructions aimed at the
agent. Keep tools that change things on `approval`.

**If the agent says a service is not reachable**, it probably fetched the URL itself. Name the tool: *"Use the
openalex__search_works tool; do not fetch URLs."*

#### GitHub

`dr-tako connect github` does the steps below, as the guided mode does, and marks the server `"opt_in": true`: give it to a
sandbox with `"servers": ["github"]`.

Uses [GitHub's MCP server](https://github.com/github/github-mcp-server) in Docker. It has not yet been run with a real
agent ([manual test](MANUAL_TESTS.md#m-an-agent-that-finds-code-on-github-p2)).

1. `docker pull ghcr.io/github/github-mcp-server`, so the first start does not time out.
2. Create a [fine-grained token](https://github.com/settings/personal-access-tokens), read only, limited to the
   repositories you need:
   ```sh
   mkdir -p ~/.dr-tako/secrets
   read -rs TOKEN      # paste the token
   (umask 077; printf 'GITHUB_PERSONAL_ACCESS_TOKEN=%s\n' "$TOKEN" > ~/.dr-tako/secrets/github.env); unset TOKEN
   ```
3. In `lab.json`:
   ```json
   "servers": {
     "github": {"command": ["docker", "run", "-i", "--rm",
       "-e", "GITHUB_PERSONAL_ACCESS_TOKEN",
       "ghcr.io/github/github-mcp-server", "stdio", "--read-only"]}
   }
   ```
4. `dr-tako tools github`, then add some to `policy.tools`, for example `"github__get_file_contents": "approval"`.

`--read-only` removes the server's writing tools. If you drop it, keep those on `approval`.

### Permissions

`policy.tools` sets each tool for all agents; `policy.agents.<agent>` overrides it for one
([example 5](#5-give-agents-different-permissions)). Start a new tool on `approval` and move it to `allow` once you
trust it. Changes apply at once with `dr-tako config apply` and cancel waiting requests.

### Supervising and notifications

Requests appear in the `dr-tako run` terminal and on the full-screen interface. From any terminal:

```sh
dr-tako approve           # reopen the approvals view
dr-tako approve <id>      # or: dr-tako deny <id>
dr-tako status
dr-tako halt              # no tool call runs until `resume`
dr-tako resume
```

A waiting request rings the bell and sends a desktop notification naming the agent and tool, never the arguments
(`--no-notify` turns it off). It comes only from a `run`, `approve` or full-screen window that is still open. macOS may
ask once to allow notifications; Linux needs `notify-send`.

## Configuration

Edit `lab.json` by hand and run `dr-tako config apply`, or have an assistant propose the change.

| Section | Contents | Takes effect |
|---|---|---|
| `defaults`, `sandboxes` | model, CPUs, memory, network, folders, image, ports | next start, in a new sandbox |
| `policy` | tool permissions and how long a request waits | immediately |
| `servers` | MCP servers | next start (at once from the screen) |
| `grafana` | port, time range, retention, panels, alerts | immediately (`enabled`: next start) |

Every field is in the [reference](DOCUMENTATION.md#4-configuration-reference).

**Per project:** `dr-tako project`, run in a folder, creates a file in `~/.dr-tako/projects/` whose `defaults` and
`sandboxes` override `lab.json` there. It is kept outside the project so the agent cannot edit it.

**Examples** to copy are in [`dr_tako/examples/`](../dr_tako/examples/): internet access, folders, models, sandbox
size and images, and lab-wide settings. In the full-screen interface, **Settings** (`e`), then **Examples** (`ctrl+o`),
shows what each gives and risks, and **Add to my settings** merges it into the editor. Nothing is saved until **Save**.

### Configure with an LLM

- **One request:** `dr-tako config ask "Give Codex 6 GB"`. It cannot set folders, images or ports.
- **A conversation:** it asks what you want, one question at a time, then proposes changes. Each change that widens
  access is confirmed on its own.
  ```sh
  dr-tako config chat              # lab.json, with your local model (llama.cpp or Ollama)
  dr-tako config chat --project    # this folder's settings
  dr-tako config chat --claude     # Claude does the talking
  ```
  `/quit` stops without saving.
- **Another tool:** give [`dr_tako/briefing.md`](../dr_tako/briefing.md) to any chat assistant, paste its JSON into
  `lab.json`, then run `dr-tako doctor`.

The assistant is untrusted: the lab validates what it proposes, and you confirm it. With the local model nothing leaves
your computer; with `--claude` the lab says what is sent and asks first. Do not type secrets. A small local model can
ask clumsy questions; if it drifts, use `--claude` or edit the file.

## Sandboxes and images

A sandbox is kept and reused while its settings stay the same. Changing them makes a new one and leaves the old one.

```sh
dr-tako sandboxes ls           # what each is for, and whether its image is current
dr-tako sandboxes rm <name>    # delete one, with the work inside it
dr-tako sandboxes prune        # delete those nothing uses, after asking
```

### Several projects at once

Run `dr-tako run` in each project folder. Grafana is shared, with a **Sandbox** selector; each `run` terminal asks
about its own sandbox, and `dr-tako approve` about all. `dr-tako stop` stops the session of the folder you are in,
`dr-tako stop --all` everything.

### Agent images and updates

The first sandbox of an agent downloads its image; later ones reuse that exact version. **Run `dr-tako update` from
time to time** (`b` then `u` on the screen), or agents miss fixes, security ones included. `doctor` warns after 30 days.
An existing sandbox keeps its image until you delete it.

### Your own image

To add tools, name your image in `lab.json` or the project file:

```json
"opencode": {"image": "myteam/tools:1"}
```

- **It must contain the agent:** build it `FROM` the image `sbx` uses for that agent (`sbx create` prints it under
  "Image").
- `sbx` has its own image store: push to a registry, or `docker save myteam/tools:1 -o tools.tar && sbx template load
  tools.tar`.
- `sbx` pulls it outside the sandbox's network rules: use images you trust.

## Limits

- Only tool calls are supervised. What an agent runs in its sandbox, including on shared folders, is not logged.
- **Verified live:** OpenCode with a local model. **Not verified:** Claude Code, Codex, Copilot and Cursor calling a
  tool in a real session, and any Linux session.
- Single user.

The full list is in the [security model](DOCUMENTATION.md#11-security-model-and-limits).
