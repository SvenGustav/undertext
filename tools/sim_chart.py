"""The simulated TV's runs (data/sim/history.json, written by tools/sim_tv.py) as one CSV, one line for each run and
feature, for the chart of how the delays change from one update to the next.

    .venv\\Scripts\\python.exe tools\\sim_chart.py      writes data/sim/runs.csv"""
import csv
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "data" / "sim"


def main() -> None:
    hist = json.loads((SIM / "history.json").read_text(encoding="utf-8"))
    out = SIM / "runs.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["run", "run_at", "label", "pc_load", "feature", "n", "p50", "p90", "p99", "max", "old_p50", "old_p90", "old_p99"])
        for i, e in enumerate(hist, 1):
            at = datetime.strptime(e["run"], "%Y%m%d-%H%M%S").astimezone().isoformat(timespec="minutes")
            ag = e.get("against") or {}  # (the real code, measured in turn with it: tools/sim_tv.py --against)
            for feat, s in e["features"].items():
                o = ag.get(feat)
                w.writerow([i, at, e["label"], e.get("load", ""), feat, s["n"], round(s["p50"]), round(s["p90"]), round(s["p99"]), round(s["max"])]
                           + ([round(o["p50"]), round(o["p90"]), round(o["p99"])] if o else ["", "", ""]))
    print(out, len(hist), "runs")


if __name__ == "__main__":
    main()
