# Changelog

## 0.8.0 (2027-01-02)

### Added
- Guided mode, a task *Work on my project*: you choose whether the assistant only reads your folder or also changes it, a second folder it can write in, for tests for instance, and what it may download.
- Guided mode, *Work on a copy of my project*: give a GitHub address and a folder, and the repository is downloaded there first. The two GitHub tick boxes also apply to this task.
- Dr.Tako is a package on PyPI: `uv tool install dr-tako`, or `pipx install dr-tako`.
- `run --skills FOLDER` and the `skills` setting: your skills, copied into Claude Code, Codex or OpenCode at each start.
- `stop` lists the Git configuration and hooks that changed in a folder shared read and write: Git may run what they name.
- `dr-tako git` also marks every changed program, build files such as `Dockerfile`, and files that instruct or start a coding agent (`CLAUDE.md`, `AGENTS.md`, `.mcp.json`...).

### Changed
- Textual is installed with Dr.Tako, so the guided mode always works. `dr-tako[tui]` is still accepted.
- `uninstall` names the command that removes the program: uv, pipx or pip.
- Without Docker, `run` starts without Grafana and says so, instead of failing.
- `doctor` only warns about the model of an agent never used, and says when the company gateway has no key.
- The limit of 5 waiting approvals is counted for each sandbox, not for all those of one agent.
- Arguments cut in the log are marked, with their full size.
- `config ask` and `config chat` also work with a model on Ollama, and use the one in `lab.json` when it answers.
- One slow tool server no longer holds up the others of the same sandbox.

### Fixed
- `git apply` and `git push` could take the commit shown from a deleted sandbox, when a new one had the same settings.
- A stuck `sbx` no longer blocks the other commands for ever, `prune` and `uninstall` no longer block them while asking, and a command that waits for another says so.
- A start just after the computer woke up could fail, as `sbx` refused every folder until it had refreshed its policy. The lab now asks it to at each start, and a sandbox that cannot be created gives a short reason instead of the whole `sbx create` command.
- The full-screen interface could fail when it closed while showing output.
- `setup` said that a model Ollama runs on its own servers was "on this machine".
- A tool server's code was not recognised in `--directory=/x`, `sh -c "cd /x && ..."`, `docker -v /x:/app` or a virtual environment, so its folder could be shared with an agent. Such a folder is now refused.
- The guided mode shows an agent's words in quotes on one line, and says when they are cut: they could imitate the lab's own text.
- The result of a Git operation is shown even if its window was closed meanwhile, and a long diff cut in the guided mode says so.

## 0.7.0 (2026-12-26)

### Changed
- The Grafana dashboard opens with no login, read only. Editing it still needs the `admin` password.

### Added
- `dr-tako git status` and `diff`: the commits and uncommitted work of a clone, seen from your computer.
- `dr-tako git commit` and `discard` for the clone's uncommitted work.
- `dr-tako git apply`: merge, cherry-pick or branch the reviewed commits, with Git hooks off.
- `dr-tako git sync`: your new commits into a clone, which otherwise keeps those it started with.
- `dr-tako git push [--pr]`: the reviewed commits to a branch of their own, with your credentials.
- On the full-screen interface, **Git** (`c`): the same review and steps.
- In the guided mode, a task *Work on a copy of my project*, and **Review the changes in its copy** to keep or throw away what was done.

### Fixed
- A clone from a subfolder of a repository, a Git worktree or a submodule, which `sbx` rejects, is refused before anything is started.
- `stop` says that uncommitted work is not fetched when a clone has no new commits.
- The documentation says that the agent of a clone can read the whole source folder, and that a reused clone does not receive your newer commits.

## 0.6.0 (2026-12-25)

### Renamed
- Agent Lab is now **Dr.Tako**: the `dr-tako` command, the `dr_tako` package, `DR_TAKO_HOME` and `~/.dr-tako`. Settings and history are copied from `~/.agentlab` on the first run; sandboxes and Grafana volumes are made again. See [Coming from Agent Lab](docs/DOCUMENTATION.md#coming-from-agent-lab). The entries below use the earlier name.

### Added
- Ready-made scenarios in the guided mode and the examples: research and bibliography, Python project, Rust project, private data analysis. Public GitHub reading and your own repositories (asking each time) are chosen separately.
- A `servers` sandbox setting limits which tool servers a sandbox is offered and may call. Servers added by `connect` are opt-in: only sandboxes that name them get them.
- One summary of what a sandbox can reach, shown by the guided mode, the full screen (`x`) and `run`.
- OpenCode can use its own models and providers: `--model own`, or the choice in the guided mode.
- A form for the organisation's model gateway, in both interfaces.
- Dr. Octo, the logo of both interfaces, in large rectangular glasses.
- A bibliography tool server (arXiv, BibTeX, references and citations) and `dr-tako connect github|bibliography|openalex`.
- A guided mode for newcomers, beside the full-screen interface (`v` switches): requirements, AI, task, a plain preview, then one screen to follow the assistant. `run --no-grafana`.
- New sandboxes are made from the agent image already cached: `agentlab update` (or `b` then `u` on the full-screen interface) downloads a newer one. `doctor` warns when it is over 30 days old.
- A catalogue of configuration examples in `agentlab/examples/`. In the settings editor of the full-screen interface they are listed by group, with what each opens and risks, and can be combined; the guide is there too.
- Folders and websites can be added to a running sandbox until its session stops: `agentlab grant` / `revoke`, and buttons on the full-screen interface.
- On the full-screen interface: add and remove MCP servers with per-tool permissions, and edit a project's settings file.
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

### Changed, for safety
- The guided mode starts only what it showed, and saves the choice once the assistant has started.
- `run` lists `sbx`'s global network rules in its summary, and does not start a restricted sandbox when they cannot be read.
- A server's key is not sent to another address or command without your say. The gateway's key is kept per address and data folder: type it once more.
- No tool server is started to list its tools while halted, stopping or changed. An approval belongs to the run that asked.
- Each demo starts from a fresh sample.

### Fixed
- A clone with changes not committed, stashes or loose commits is no longer deleted; `sandboxes rm --discard` does.
- `attach` is refused for a session that is stopping or half started, and `grant folder` says to open the agent first.
- Settings are saved only if unchanged since they were read, and put back if the permissions cannot be applied.
- A tool server in a folder an agent can see is refused before it is run.
- Moving an agent to a hosted or cloud model is shown as an access change.
- A sandbox with more access than its settings (folders, ports, hosts) is no longer reused; `run` says what is extra.
- A sandbox whose creation was interrupted is made again, and an interrupted start shows as such.
- `sandboxes ls` shows each sandbox's image; `run` and `doctor` warn about global `sbx` allow rules.
- Settings and session records are written in one step, so none is ever read half-written.
- Hosts and ports are compared in one spelling (`PyPI.org.:0443` is `pypi.org:443`); a malformed `ports` gives a message.
- A sandbox can have 16 requests in progress; an upstream server has 60 seconds in all.
- `stop` exits with an error when something did not stop or could not be removed.
- Each data folder has its own Grafana stack; `~/.agentlab` keeps its name and history. Stop sessions of other folders before upgrading.
- Monitoring reads only new audit events at each scrape.
- `sandboxes rm` (and the delete button) fetches a clone's commits first and keeps the sandbox if that fails; `prune` also does so for clones asked for in the settings.
- A tool call that waited behind another one is checked again when it is sent: halt, stop, a changed permission or a replaced server now refuse it.
- A read-only folder inside a writable one, which the agent could get around, and folders overlapping a clone are refused.
- A plain `run` no longer replaces a `:clone` or `:ro` of the current folder, set in `lab.json` or the project file, with a read and write share. `--rw` asks for that explicitly.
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
