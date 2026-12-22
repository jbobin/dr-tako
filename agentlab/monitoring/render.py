"""Generate the Grafana dashboard and Prometheus rules from the grafana section of lab.json."""
import json
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
# The templates are written with these values.
WINDOW, AGE, DENIED = "[5m]", "* 0.6)", "[5m])) > 2"

def replace_once(text, old, new):
    if old not in text:
        raise ValueError(f"Template no longer contains: {old}")
    return text.replace(old, new, 1)

def make_way(path):
    """Docker creates an empty folder where a mounted file is missing: remove it, so the file can be written.
    A folder with anything in it is left, and the write fails."""
    if path.is_dir():
        path.rmdir()
    return path

def readable(output):
    """The containers run as their own users. Linux enforces file modes, whatever your umask; the folder above
    stays yours alone. None of these files holds a secret."""
    for path in (output, *output.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)

def stage(output):
    """Copy the fixed files of the stack next to the rendered ones, so Docker mounts them from the data folder."""
    output = Path(output)
    for name in ("compose.yaml", "prometheus.yml", "exporter.py", "provisioning"):
        source = HERE / name
        for file in (source.rglob("*") if source.is_dir() else [source]):
            if file.is_file():
                target = output / file.relative_to(HERE)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, make_way(target))  # in place, like render(), for running mounts
    readable(output)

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
    make_way(output / "dashboards" / "agentlab.json").write_text(json.dumps(board, indent=2) + "\n", encoding="utf-8")

    rules = (HERE / "alerts.yml").read_text(encoding="utf-8")
    rules = replace_once(rules, AGE, f"* {alerts['approval_age_fraction']})")
    rules = replace_once(rules, DENIED, f"{window})) > {alerts['denied_calls']}")
    make_way(output / "alerts.yml").write_text(rules, encoding="utf-8")
    readable(output)
    return {"DASHBOARD_DIR": str(output / "dashboards"), "ALERTS_FILE": str(output / "alerts.yml"),
            "RETENTION_DAYS": str(grafana["retention_days"]), "GRAFANA_PORT": str(grafana["port"])}
