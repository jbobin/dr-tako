"""Which version of each agent's kit the lab uses, so that a new sandbox is made from sbx's local cache.
The first sandbox of an agent records it; only `agentlab update` moves it."""
import datetime
import json
import re

from agentlab import paths
from agentlab import sessionlog

DAYS = 30  # older than this, `doctor` and the full-screen interface say so
# It goes into an sbx command line, so nothing but a kit pinned by digest is taken from the file.
REFERENCE = re.compile(r"[a-z0-9][\w./:-]*@sha256:[0-9a-f]{64}", re.ASCII)

def path():
    return paths.RUN / "images.json"

def load():
    """{agent: {"reference", "date"}}. A missing or damaged file only means nothing is pinned."""
    try:
        document = json.loads(path().read_text(encoding="utf-8"))
        return {agent: pin for agent, pin in document.items()
                if REFERENCE.fullmatch(pin["reference"]) and datetime.date.fromisoformat(pin["date"])}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}

def reference(agent):
    return load().get(agent, {}).get("reference")

def save(agent, ref, date=None):
    document = {**load(), agent: {"reference": ref, "date": (date or datetime.date.today()).isoformat()}}
    path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    sessionlog.private_write(path(), json.dumps(document, indent=2) + "\n")

def old(today=None):
    today = today or datetime.date.today()
    return sorted(agent for agent, pin in load().items()
                  if (today - datetime.date.fromisoformat(pin["date"])).days > DAYS)

def warning():
    agents = old()
    return (f"The cached image of {', '.join(agents)} is over {DAYS} days old and may miss security updates: "
            "run `agentlab update`.") if agents else None
