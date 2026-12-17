"""CLI for the alert dispatcher. See fiman.alerts.dispatch for the workflow."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

from fiman.alerts import dispatch


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.alerts")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("assess", help="combine flood map and forecast, prepare an alert")
    a.add_argument("--aoi", default="msimbazi")
    a.add_argument("--zone", default="msimbazi_lower")
    a.add_argument("--bucket", default=os.environ.get("FIMAN_GCS_BUCKET"))
    a.add_argument("--flood-summary", help="path or gs:// URL (default: bucket latest)")
    a.add_argument("--forecast", help="path or gs:// URL (default: bucket latest)")
    a.add_argument("--gauges", help="gauges.json from fiman.gauges (optional)")
    a.add_argument("--status", default=os.environ.get("CAP_STATUS", "Exercise"),
                   choices=["Exercise", "Test", "Actual"])
    a.add_argument("--out", required=True, help="directory for alert.json and alert.xml")
    s = sub.add_parser("send", help="send a prepared alert")
    s.add_argument("dir")
    args = p.parse_args(argv)

    if args.cmd == "send":
        alert = json.loads((Path(args.dir) / "alert.json").read_text(encoding="utf-8"))
        print(json.dumps(dispatch.send(alert), indent=2))
        return 0

    now = dt.datetime.now(dt.timezone.utc)
    bucket_path = f"gs://{args.bucket}" if args.bucket else None
    flood = dispatch.read_json(args.flood_summary or (
        bucket_path and f"{bucket_path}/flood/{args.aoi}/latest.json"))
    forecast = dispatch.read_json(args.forecast or (
        bucket_path and f"{bucket_path}/forecast/{args.aoi}/latest.json"))
    decision = dispatch.decide(flood, forecast, now, dispatch.read_json(args.gauges))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if decision["level"]:
        alert = dispatch.prepare(decision, flood, args.zone, args.status, now)
        (out / "alert.json").write_text(json.dumps(alert, indent=2), encoding="utf-8")
        (out / "alert.xml").write_text(alert["cap_xml"], encoding="utf-8")
    print(json.dumps(decision, indent=2))
    if gh_out := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"level={decision['level'] or ''}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
