#!/bin/sh
# Start one agent (claude, codex or opencode; default opencode) with Grafana.
# --model local|anthropic|openai|gateway and --network provider|all override lab.json for the session.
cd -- "$(dirname -- "$0")" && exec python3 -m agentlab.session start "$@"
