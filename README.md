<p align="center">
  <img src="docs/agentlab-octopus.png" width="240"
       alt="Agent Lab's symbol: an octopus in a lab coat supervising a small robot in a sandbox">
</p>

# Agent Lab

Coding agents (Claude Code, Codex, OpenCode, Copilot, Cursor) or a plain shell in Docker Sandboxes, with a
default-deny network, your approval for tool calls, a Grafana view and a log of each session. It runs on macOS and
Linux. The agents get supervised tools from any MCP server you plug into it.

## Requirements

- Python 3.10 or later, and Docker with Compose.
- [Docker Sandboxes](https://docs.docker.com/sandboxes-cli/install/) (`sbx`), logged in with `sbx login`.
- A model: llama.cpp on `127.0.0.1:8080` or Ollama on `127.0.0.1:11434`, or a hosted account or gateway.
- On Linux: what `sbx` needs, currently Ubuntu 24.04 or later with KVM, and your user in the `kvm` group. **The lab's
  tests run on Linux; a real session there has not been tried.**

## Quick start

```sh
pip install '.[tui]' # once, from the source folder: adds the `agentlab` command and its full-screen interface
sbx settings set ssh.agentForwardingEnabled false && sbx daemon restart    # once
agentlab doctor      # check what is missing and how to fix it

cd ~/code/my-project
agentlab run         # OpenCode on this folder; or: run claude, codex, copilot, cursor, shell
agentlab stop        # from another terminal: stop it and write the session log
```

The first run asks which model to use. `run` then opens Grafana and a terminal with the agent, and stays open to ask
for your approvals. If it finds no terminal to open (a Linux server, say), it prints the `agentlab attach` command to
run instead.

The first time, `sbx` asks in the agent's terminal whether the sandbox may reach `localhost:17434`, its model service:
read it and answer. Then try: *"Search OpenAlex for papers on sparse blind source separation."* The call appears in the
`run` terminal; answer `y` to let it through.

For local models, `run` turns on model routing in `sbx`, a setting for your whole machine, and restarts the `sbx`
daemon if no sandbox is running.

## New here? Use the guided mode

Type `agentlab` alone and choose **Guided**: it checks what is missing, asks which AI and which task, shows what the
assistant will be able to do, and starts it. Approvals are then asked in plain words. `v` switches to the full screen
below. See [Start here](docs/GUIDE.md#start-here-the-guided-mode).

## One screen instead of commands

Type `agentlab` alone in a terminal: sessions, waiting requests, recent events and the output of each operation on one
screen. `n` starts an agent (on the folder you launched from, or another), `a` attaches, `r` reviews a request, `s`
stops, `h` halts. Quitting leaves the sessions running. See the [guide](docs/GUIDE.md#the-full-screen-interface).

Buttons on the same screen change what an agent can reach: add a folder or a website to a running sandbox (until it
stops), manage MCP servers and their permissions, and edit a project's settings file.

## Before you use it on real work

- **`run` shares the folder you are in with the agent, read and write** (unless your settings list it as `:ro` or `:clone`). Add `--ro` for read only, `--clone` for a private copy of a Git repository (safest), or `--no-folder`. Review what the agent changed before you run any of it, including hooks and scripts.
- Only MCP tool calls are supervised and logged. Commands and file edits inside the sandbox are not.
- With a hosted or gateway model, your prompts and what the agent reads leave your computer.
- OpenCode with a local model is checked end to end. Claude Code, Codex, Copilot and Cursor have not yet been seen calling a tool in a real session. See [Limits](docs/GUIDE.md#limits).

## Everyday commands

| Command | Does |
|---|---|
| `agentlab` | the full-screen interface |
| `agentlab run [agent]` | start an agent on this folder (`--ro`, `--rw`, `--clone`, `--no-folder`, `--model`, `--network`) |
| `agentlab attach <agent>` | open a running agent in this terminal |
| `agentlab approve` / `status` / `halt` / `resume` | supervise |
| `agentlab stop [--all] [--remove]` | stop; `--remove` also deletes the sandbox and the work inside it |
| `agentlab grant` / `revoke` | add or take back a folder or website while running |
| `agentlab setup` | choose the model |
| `agentlab project` | this folder's own settings |
| `agentlab config ask "…"` / `config chat` / `config apply` | change settings: one request, a guided conversation, or push a hand edit |
| `agentlab sandboxes ls` / `prune` | list the sandboxes the lab made, or delete the ones nothing uses any more |
| `agentlab update [agent]` | download newer agent images; otherwise new sandboxes use the cached ones |
| `agentlab doctor` | check the requirements |
| `agentlab uninstall` | remove the lab's sandboxes, volumes and providers |

Settings and data are in `~/.agentlab/` (`AGENTLAB_HOME` to change it). `agentlab --help` lists everything.

## Documentation

- [Guide](docs/GUIDE.md): what to do, by task: accounts and gateways, sharing folders, testing a project from a scratch folder, clones, internet access, MCP servers, configuring with an LLM.
- [Commented examples](agentlab/examples/) of `lab.json` and project settings.
- [Reference](docs/DOCUMENTATION.md): every setting, how it works, security model, troubleshooting.
- [Manual test plan](docs/MANUAL_TESTS.md): what to run by hand, agent by agent.
- [Changelog](CHANGELOG.md), [Security](SECURITY.md), [Contributing](CONTRIBUTING.md).

Tests: `python3 -m unittest discover tests` (offline). `python3 tests/live_smoke.py` checks network refusal, tool reload and approvals in a real, temporary sandbox.

## License

Copyright (c) 2026 <copyright holder>

Agent Lab is free software under the [CeCILL 2.1](LICENSE) license (SPDX `CECILL-2.1`), which is compatible with the
GNU GPL.
