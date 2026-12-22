# Changelog

## 0.6.0 (unreleased)

### Added
- A full-screen interface: `agentlab` with no command, with the optional `tui` dependency (`pip install '.[tui]'`).
- The `agentlab` command, installed with `pip`: `run`, `stop`, `attach`, `approve`, `doctor`, `setup` and others.
- `run` works in any project folder and shares it with the agent, read and write (`--ro`, `--no-folder`).
- Agents `shell`, `copilot` and `cursor`, next to `claude`, `codex` and `opencode`.
- Remote MCP servers over HTTP, under the same approvals and log as local ones.
- Several sessions at once, one shared Grafana with a sandbox selector.
- Per-project settings, kept outside the project.
- Linux support (unit tests only so far).
- `agentlab run --clone` and `/path:clone` folders: the agent works on a private copy of a Git repository; `stop` fetches its commits into `refs/sandboxes/`.
- `agentlab config chat [--project] [--claude]`: an assistant primed with `agentlab/briefing.md` interviews you; access changes are confirmed one by one. Guide: configure with an LLM.
- Guide: give an agent internet access (named hosts, provider hosts, tools through the gateway); egress takes effect in a new sandbox.
- Guide: test a project from a scratch folder (project read only, agent workspace read and write).
- Desktop notification (and bell) when a request waits; `--no-notify` turns it off.
- `agentlab sandboxes prune` and `agentlab uninstall`; clones with unfetched commits are never deleted by `stop --all --remove`, `prune` or `uninstall`.
- `agentlab doctor` warns when `sbx` is not the version the lab was tested with (0.57).
- SECURITY.md, CONTRIBUTING.md and `ruff` in CI.
- `image` and `ports` sandbox settings: your own container image, and ports published on 127.0.0.1. The port alert ignores listed ports.
- CeCILL 2.1 license, test workflow.

### Fixed
- Empty folders left by Docker where Grafana's files belong no longer block `run` and `stop`, and `stop` shuts the containers down even when those files cannot be prepared.

### Changed
- Data lives in `~/.agentlab/`. `lab.json` is version 3 (shared `defaults`); version 2 is converted and kept.
- Approvals return the result directly when given within 45 seconds.
- `stop --remove` deletes the stopped session's sandbox; `stop --all --remove` deletes all of the lab's.

### Removed
- `start.sh`, `stop.sh` and the HTML overview.

### Fixed
- A changed MCP server is picked up when a sandbox is reused.
- `sbx` settings are not written when the restart they need would be refused.

## 0.5.0

First version kept in Git: one `lab.json` for Claude Code, Codex and OpenCode in Docker Sandboxes, supervised from
Grafana.
