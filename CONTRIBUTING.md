# Contributing

```sh
git clone <the repository> && cd agent-lab
pip install -e '.[tui]'                # [tui]: Textual, for the full-screen interface and its tests
python3 -m unittest discover tests     # offline: no sandbox, container or model is started
```

- **Standard library only** at run time, except the optional full-screen interface (`agentlab/tui.py`, Textual): nothing else may need it. Python 3.10 or later; macOS and Linux.
- **Lint:** `pip install ruff && ruff check .` (real errors only; the rules are in `pyproject.toml`). CI runs it.
- **Live check:** `python3 tests/live_smoke.py` needs `sbx` and runs in a temporary `shell` sandbox. Run it when you change how the lab talks to `sbx`.
- **Manual tests:** [docs/MANUAL_TESTS.md](docs/MANUAL_TESTS.md) covers what unit tests cannot: real agents, the desktop banner, Grafana by eye.
- **Where things live:** the table in [docs/DOCUMENTATION.md](docs/DOCUMENTATION.md#14-developer-guide), with how to add a setting, a tool, a panel or an alert.
- **Adding an agent:** add it to `MODEL_AGENTS` or `OWN_ACCOUNT_AGENTS` in `agentlab/settings.py` (which build `AGENTS`) and to `AGENT_PROGRAMS` in `agentlab/sandboxes.py`; then follow what the tests for the existing agents check (sandbox creation, model routing, MCP connection).
- **Changing a sandbox's identity** (anything in `sandboxes.resource_name`) makes every user's sandbox new. A setting at its default must leave existing names unchanged; there is a test for it.
- **The briefing** (`agentlab/briefing.md`) tells the configuration assistant what each setting means. When you add or change a setting, update it; a test fails if a sandbox field or value is missing.
- One change per commit, with its tests and its documentation (`docs/`, `CHANGELOG.md`).
- Security issues: see [SECURITY.md](SECURITY.md), not a public issue.
