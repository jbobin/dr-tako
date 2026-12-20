#!/bin/sh
# Stop everything this lab started and write the session log.
cd -- "$(dirname -- "$0")" && exec python3 -m agentlab.session stop "$@"
