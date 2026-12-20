"""Generate the Grafana dashboard and Prometheus rules from the grafana section of lab.json."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The templates are written with these values.
WINDOW, AGE, DENIED = "[5m]", "* 0.6)", "[5m])) > 2"

def replace_once(text, old, new):
    if old not in text:
        raise ValueError(f"Template no longer contains: {old}")
    return text.replace(old, new, 1)

def render(grafana, output):
    """Write files in place (same inode) so running bind mounts see the change."""
    output = Path(output)
    (output / "dashboards").mkdir(parents=True, exist_ok=True)
    alerts = grafana["alerts"]
    window = f"[{alerts['window_minutes']}m]"

    board = json.loads((HERE / "dashboards" / "agentlab.json").read_text(encoding="utf-8"))
    board["refresh"] = grafana["refresh"]
    board["time"] = {"from": "now-" + grafana["time_range"], "to": "now"}
    board["panels"] = [p for p in board["panels"] if p["title"] not in grafana["hidden_panels"]]
    for panel in board["panels"]:
        for target in panel["targets"]:
            target["expr"] = target["expr"].replace(WINDOW, window)
    (output / "dashboards" / "agentlab.json").write_text(json.dumps(board, indent=2) + "\n", encoding="utf-8")

    rules = (HERE / "alerts.yml").read_text(encoding="utf-8")
    rules = replace_once(rules, AGE, f"* {alerts['approval_age_fraction']})")
    rules = replace_once(rules, DENIED, f"{window})) > {alerts['denied_calls']}")
    (output / "alerts.yml").write_text(rules, encoding="utf-8")
    return {"DASHBOARD_DIR": str(output / "dashboards"), "ALERTS_FILE": str(output / "alerts.yml"),
            "RETENTION_DAYS": str(grafana["retention_days"]), "GRAFANA_PORT": str(grafana["port"])}
