import datetime as dt
import json

from fiman.alerts import dispatch
from fiman.alerts.__main__ import main

NOW = dt.datetime(2026, 4, 20, 6, 0, tzinfo=dt.timezone.utc)


def _flood(level, scene="2026-04-19T15:40:00Z"):
    return {"alert_level": level, "event_scene_times": [scene],
            "flooded_area_km2": 2.4, "exposed_population": 15300}


def test_old_flood_map_is_ignored():
    d = dispatch.decide(_flood("warning", "2026-04-08T15:40:00Z"), {"alert_level": None}, NOW)
    assert d["level"] is None


def test_highest_level_wins():
    d = dispatch.decide(_flood("watch"), {"alert_level": "warning"}, NOW)
    assert d == {"level": "warning", "flood_level": "watch", "forecast_level": "warning"}


def test_assess_cli_writes_cap_and_sms(tmp_path, monkeypatch):
    monkeypatch.delenv("FIMAN_GCS_BUCKET", raising=False)
    gh_out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    scene = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (tmp_path / "flood.json").write_text(json.dumps(_flood("warning", scene)))
    (tmp_path / "fc.json").write_text(json.dumps({"alert_level": "watch"}))
    out = tmp_path / "alert"
    assert main(["assess", "--flood-summary", str(tmp_path / "flood.json"),
                 "--forecast", str(tmp_path / "fc.json"), "--out", str(out)]) == 0
    alert = json.loads((out / "alert.json").read_text())
    assert alert["level"] == "warning" and alert["status"] == "Exercise"
    assert alert["sms"].startswith("ONYO LA MAFURIKO Msimbazi Chini")
    assert "<status>Exercise</status>" in (out / "alert.xml").read_text()
    assert "level=warning" in gh_out.read_text()


def test_assess_cli_no_alert(tmp_path, monkeypatch):
    monkeypatch.delenv("FIMAN_GCS_BUCKET", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    (tmp_path / "fc.json").write_text(json.dumps({"alert_level": None}))
    assert main(["assess", "--forecast", str(tmp_path / "fc.json"), "--out", str(tmp_path / "a")]) == 0
    assert not (tmp_path / "a" / "alert.json").exists()


def test_send_marks_exercise_sms(monkeypatch):
    sent = {}

    def fake_send(recipients, message):
        sent.update(recipients=recipients, message=message)
        return {"ok": True}

    monkeypatch.setattr("fiman.alerts.sms.send_sms", fake_send)
    monkeypatch.setenv("AT_RECIPIENTS", "+255700000001, +255700000002")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    result = dispatch.send({"sms": "ONYO", "status": "Exercise", "zone": "z", "level": "warning",
                            "cap_xml": "<x/>"})
    assert result["sms"] == [{"ok": True}] and result["recipients"] == 2
    assert sent["recipients"] == ["+255700000001", "+255700000002"]
    assert sent["message"].startswith("[ZOEZI/EXERCISE]")


def test_residents_only_get_actual_alerts(monkeypatch):
    monkeypatch.setenv("AT_RECIPIENTS", "+255700000001")
    monkeypatch.setattr(dispatch, "subscribers", lambda zone: ["+255711111111", "+255700000001"])
    base = {"zone": "msimbazi_lower"}
    assert dispatch.recipients_for({**base, "status": "Exercise"}) == ["+255700000001"]
    assert dispatch.recipients_for({**base, "status": "Actual"}) == ["+255700000001", "+255711111111"]


def test_gauge_level_can_raise_the_alert():
    d = dispatch.decide(None, {"alert_level": "watch"}, NOW, {"alert_level": "evacuate"})
    assert d["level"] == "evacuate" and d["gauge_level"] == "evacuate"
