<p align="center">
  <img src="docs/agentlab-octopus.png" width="240"
       alt="Agent Lab's symbol: an octopus in a lab coat supervising a small robot in a sandbox">
</p>

# Agent Lab

Run coding agents (Claude Code, Codex, OpenCode, Copilot, Cursor) or a plain shell in Docker Sandboxes, with a
default-deny network, your approval for tool calls, a Grafana view and a log of each session. It runs on macOS and
Linux (on Linux only the tests have run, not a real session).

## Install

You need Python 3.10 or later, [Docker Sandboxes](https://docs.docker.com/sandboxes-cli/install/) (`sbx`, then
`sbx login`), and a model: llama.cpp or Ollama on your computer, or a hosted account. Docker with Compose is needed for
Grafana. Details: [installation](docs/DOCUMENTATION.md#2-installation). Install from the source folder: the `agentlab`
on PyPI is another project.

```sh
pip install '.[tui]'                                                       # from the source folder
sbx settings set ssh.agentForwardingEnabled false && sbx daemon restart    # once
```

## Start

**New here:** type `agentlab` and choose **Guided**. It checks what is missing, asks which AI and which task, shows what
the assistant will be able to do, and starts it. See [Start here](docs/GUIDE.md#start-here-the-guided-mode).

**From the command line:**

```sh
agentlab doctor          # what is missing, and how to fix it
cd ~/code/my-project
agentlab run             # OpenCode on this folder; or: run claude, codex, copilot, cursor, shell
agentlab stop            # from another terminal
```

`run` opens Grafana and a terminal with the agent, and stays open to ask for your approvals. The first time, `sbx` asks
in the agent's terminal whether the sandbox may reach `localhost:17434`, its model service: read it and answer.

`agentlab` alone also has a [full-screen interface](docs/GUIDE.md#the-full-screen-interface) that does all of this on
one screen.

## Before you use it on real work

- **`run` shares the folder you are in with the agent, read and write**, unless your settings say otherwise. Use
  `--clone` for a private copy of a Git repository (safest), `--ro` for read only, or `--no-folder`. Read what the agent
  changed before you run any of it, including hooks and scripts.
- Only tool calls are supervised and logged. Commands and file edits inside the sandbox are not.
- With a hosted or gateway model, your prompts and what the agent reads leave your computer.
- Only OpenCode with a local model is checked end to end. See [what is verified](docs/GUIDE.md#limits).
- For local models, `run` turns on model routing in `sbx`, a setting for your whole computer.

## Commands

| Command | Does |
|---|---|
| `agentlab` | guided mode or full-screen interface |
| `agentlab run [agent]`, `stop` | start an agent on this folder; stop it and write the session log |
| `agentlab attach <agent>` | open a running agent in this terminal |
| `agentlab approve`, `status`, `halt`, `resume` | supervise |
| `agentlab grant`, `revoke` | add or take back a folder or website while running |
| `agentlab setup`, `project`, `config` | settings |
| `agentlab sandboxes`, `update` | the lab's sandboxes and agent images |
| `agentlab doctor`, `uninstall` | check the requirements; remove everything |

Settings and data are in `~/.agentlab/` (`AGENTLAB_HOME` to change it). `agentlab <command> --help` lists the options.

## Documentation

- [Guide](docs/GUIDE.md): how to do each task.
- [Reference](docs/DOCUMENTATION.md): every command and setting, security model, troubleshooting.
- [Commented examples](agentlab/examples/) of `lab.json` and project settings.
- [Manual test plan](docs/MANUAL_TESTS.md), [Changelog](CHANGELOG.md), [Security](SECURITY.md),
  [Contributing](CONTRIBUTING.md).

## License

Copyright (c) 2026 <copyright holder>

Agent Lab is free software under the [CeCILL 2.1](LICENSE) license (SPDX `CECILL-2.1`), which is compatible with the
GNU GPL.
