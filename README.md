<p align="center">
  <img src="https://raw.githubusercontent.com/jbobin/dr-tako/main/docs/dr-tako-octopus.png" width="240"
       alt="Dr.Tako's symbol: an octopus in a lab coat supervising a small robot in a sandbox">
</p>

# Dr.Tako

Run coding agents (Claude Code, Codex, OpenCode, Copilot, Cursor) or a plain shell in Docker Sandboxes, with a
default-deny network, your approval for tool calls, a Grafana view and a log of each session. It runs on macOS and
Linux (on Linux only the tests have run, not a real session).

## Install

You need Python 3.10 or later, [Docker Sandboxes](https://docs.docker.com/sandboxes-cli/install/) (`sbx`, then
`sbx login`), and a model: llama.cpp or Ollama on your computer, or a hosted account. Docker with Compose is needed for
Grafana. Details: [installation](https://github.com/jbobin/dr-tako/blob/main/docs/DOCUMENTATION.md#2-installation).

```sh
uv tool install dr-tako      # or: pipx install dr-tako
sbx settings set ssh.agentForwardingEnabled false && sbx daemon restart    # once
```

[uv](https://docs.astral.sh/uv/getting-started/installation/) installs Dr.Tako apart from your other Python programs, and
fetches Python if you have none. To upgrade: `dr-tako stop --all`, then `uv tool upgrade dr-tako` (or
`pipx upgrade dr-tako`).

## Start

**New here:** type `dr-tako` and choose **Guided**. It checks what is missing, asks which AI and which task, shows what
the assistant will be able to do, and starts it. See [Start here](https://github.com/jbobin/dr-tako/blob/main/docs/GUIDE.md#start-here-the-guided-mode).

**From the command line:**

```sh
dr-tako doctor           # what is missing, and how to fix it
cd ~/code/my-project
dr-tako run              # OpenCode on this folder; or: run claude, codex, copilot, cursor, shell
dr-tako stop             # from another terminal
```

`run` opens Grafana and a terminal with the agent, and stays open to ask for your approvals. The first time, `sbx` asks
in the agent's terminal whether the sandbox may reach `localhost:17434`, its model service: read it and answer.

`dr-tako` alone also has a [full-screen interface](https://github.com/jbobin/dr-tako/blob/main/docs/GUIDE.md#the-full-screen-interface) that does all of this on
one screen.

## Before you use it on real work

- **`run` shares the folder you are in with the agent, read and write**, unless your settings say otherwise. Use
  `--clone` for a private copy of a Git repository (safest for your files, though the agent can still read them all,
  `.env` included), `--ro` for read only, or `--no-folder`. Read what the agent changed before you run any of it,
  including hooks and scripts.
- Only tool calls are supervised and logged. Commands and file edits inside the sandbox are not.
- With a hosted or gateway model, your prompts and what the agent reads leave your computer.
- Only OpenCode with a local model is checked end to end. See [what is verified](https://github.com/jbobin/dr-tako/blob/main/docs/GUIDE.md#limits).
- For local models, `run` turns on model routing in `sbx`, a setting for your whole computer.

## Commands

| Command | Does |
|---|---|
| `dr-tako` | guided mode or full-screen interface |
| `dr-tako run [agent]`, `stop` | start an agent on this folder; stop it and write the session log |
| `dr-tako attach <agent>` | open a running agent in this terminal |
| `dr-tako git status`, `diff`, `commit`, `apply`, `sync`, `push` | review and take over what an agent did in its `--clone` |
| `dr-tako run claude --skills FOLDER` | give Claude Code, Codex or OpenCode a copy of your skills |
| `dr-tako approve`, `status`, `halt`, `resume` | supervise |
| `dr-tako grant`, `revoke` | add or take back a folder or website while running |
| `dr-tako setup`, `project`, `config` | settings |
| `dr-tako sandboxes`, `update` | the lab's sandboxes and agent images |
| `dr-tako doctor`, `uninstall` | check the requirements; remove everything |

Settings and data are in `~/.dr-tako/` (`DR_TAKO_HOME` to change it). `dr-tako <command> --help` lists the options.

## Documentation

- [Guide](https://github.com/jbobin/dr-tako/blob/main/docs/GUIDE.md): how to do each task.
- [Reference](https://github.com/jbobin/dr-tako/blob/main/docs/DOCUMENTATION.md): every command and setting, security model, troubleshooting.
- [Commented examples](https://github.com/jbobin/dr-tako/tree/main/dr_tako/examples/) of `lab.json` and project settings.
- [Manual test plan](https://github.com/jbobin/dr-tako/blob/main/docs/MANUAL_TESTS.md), [Changelog](https://github.com/jbobin/dr-tako/blob/main/CHANGELOG.md), [Security](https://github.com/jbobin/dr-tako/blob/main/SECURITY.md),
  [Contributing](https://github.com/jbobin/dr-tako/blob/main/CONTRIBUTING.md).

## License

Copyright (c) 2026 the Dr.Tako authors

Dr.Tako is free software under the [CeCILL 2.1](https://github.com/jbobin/dr-tako/blob/main/LICENSE) license (SPDX `CECILL-2.1`), which is compatible with the
GNU GPL.
