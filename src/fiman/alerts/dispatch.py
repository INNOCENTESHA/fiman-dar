"""Decide whether an alert is needed, prepare it, and send it after approval.

Two steps, run as two GitHub Actions jobs:

    python -m fiman.alerts assess --out DIR   # combine flood map + forecast, write CAP and SMS
    python -m fiman.alerts send DIR           # send the prepared alert (approval-gated job)

The send job runs in a GitHub environment with required reviewers, so a named
person must approve every message before it goes out.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from fiman import config
from fiman.alerts import cap, messages
from fiman.alerts.evaluate import highest

MAX_SCENE_AGE = dt.timedelta(days=3)


def read_json(source: str | None) -> dict | None:
    """Read a JSON file from a path or from gs://bucket/path. Missing -> None."""
    if not source:
        return None
    if source.startswith("gs://"):
        from google.cloud import storage

        bucket, source = source[5:].split("/", 1)
        blob = storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT")).bucket(bucket).blob(source)
        return json.loads(blob.download_as_text()) if blob.exists() else None
    path = Path(source)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def flood_is_recent(summary: dict, now: dt.datetime) -> bool:
    times = summary.get("event_scene_times") or []
    if not times:
        return False
    newest = max(dt.datetime.fromisoformat(t.replace("Z", "+00:00")) for t in times)
    return now - newest <= MAX_SCENE_AGE


def decide(flood: dict | None, forecast: dict | None, now: dt.datetime,
           gauges: dict | None = None) -> dict:
    flood_level = flood.get("alert_level") if flood and flood_is_recent(flood, now) else None
    forecast_level = forecast.get("alert_level") if forecast else None
    gauge_level = gauges.get("alert_level") if gauges else None
    out = {
        "level": highest(flood_level, forecast_level, gauge_level),
        "flood_level": flood_level,
        "forecast_level": forecast_level,
    }
    if gauges is not None:
        out["gauge_level"] = gauge_level
    return out


def prepare(decision: dict, flood: dict | None, zone_id: str, status: str, now: dt.datetime) -> dict:
    t = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
    zone = t["zones"][zone_id]
    level = {lv["code"]: lv for lv in t["levels"]}[decision["level"]]
    area = (flood or {}).get("flooded_area_km2", 0.0) if decision["flood_level"] else 0.0
    people = (flood or {}).get("exposed_population", 0) if decision["flood_level"] else 0
    xml = cap.build_alert(
        level, zone["name"], [tuple(p) for p in zone["polygon"]],
        messages.cap_texts(level, zone["name"], area, people), status=status, sent=now,
    )
    short_zone = zone["name"].split("(")[0].strip()
    return {**decision, "zone": zone_id, "status": status,
            "sms": messages.sms_text(level["code"], short_zone), "cap_xml": xml}


SMS_BATCH = 500


def subscribers(zone_id: str) -> list[str]:
    """Phone numbers of active residents signed up for this zone (Supabase)."""
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not (url and key):
        return []
    import requests

    resp = requests.get(
        f"{url}/rest/v1/subscribers",
        params={"select": "phone", "zone_id": f"eq.{zone_id}", "active": "eq.true"},
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
        timeout=30,
    )
    resp.raise_for_status()
    return [row["phone"] for row in resp.json()]


def recipients_for(alert: dict) -> list[str]:
    """Officials from AT_RECIPIENTS, plus signed-up residents once alerts are Actual.

    Residents only receive real alerts: exercises go to the official list alone.
    """
    officials = [r.strip() for r in os.environ.get("AT_RECIPIENTS", "").split(",") if r.strip()]
    residents = subscribers(alert["zone"]) if alert["status"] == "Actual" else []
    return list(dict.fromkeys(officials + residents))


def send(alert: dict) -> dict:
    """Send SMS to officials and subscribers, and record the alert in Supabase if configured."""
    from fiman.alerts.sms import send_sms

    recipients = recipients_for(alert)
    result: dict = {"sms": [], "recipients": len(recipients), "database": None}
    sms = alert["sms"] if alert["status"] == "Actual" else f"[ZOEZI/EXERCISE] {alert['sms']}"
    for i in range(0, len(recipients), SMS_BATCH):
        result["sms"].append(send_sms(recipients[i:i + SMS_BATCH], sms))
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if url and key:
        import requests

        resp = requests.post(
            f"{url}/rest/v1/alerts",
            json={"zone_id": alert["zone"], "level": alert["level"], "status": alert["status"],
                  "cap_xml": alert["cap_xml"], "approved_by": os.environ.get("APPROVED_BY")},
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "return=minimal"},
            timeout=30,
        )
        result["database"] = resp.status_code
        resp.raise_for_status()
    return result
