import datetime as dt
from xml.etree import ElementTree as ET

from fiman import config
from fiman.alerts import cap, evaluate, messages

NS = {"c": cap.CAP_NS}


def _levels():
    t = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
    return {lv["code"]: lv for lv in t["levels"]}, t["zones"]["msimbazi_lower"]


def test_level_for():
    _, zone = _levels()
    th = zone["flooded_area_km2"]
    assert evaluate.level_for(th, 0.1) is None
    assert evaluate.level_for(th, 0.5) == "watch"
    assert evaluate.level_for(th, 3) == "warning"
    assert evaluate.level_for(th, 9) == "evacuate"
    assert evaluate.highest("watch", None, "warning") == "warning"


def test_sms_texts_fit_two_sms_segments():
    for code in evaluate.ORDER:
        assert len(messages.sms_text(code, "Jangwani")) <= 160


def test_cap_alert_is_valid_shape():
    levels, zone = _levels()
    lv = levels["warning"]
    xml = cap.build_alert(
        lv, zone["name"],
        [(-6.80, 39.25), (-6.80, 39.29), (-6.83, 39.29), (-6.80, 39.25)],
        messages.cap_texts(lv, zone["name"], 2.4, 15300),
        sent=dt.datetime(2026, 4, 20, 6, 0, tzinfo=dt.timezone.utc),
    )
    root = ET.fromstring(xml.split("?>", 1)[1])
    assert root.tag == f"{{{cap.CAP_NS}}}alert"
    assert root.find("c:status", NS).text == "Exercise"
    assert root.find("c:sent", NS).text == "2026-04-20T09:00:00+03:00"
    infos = root.findall("c:info", NS)
    assert [i.find("c:language", NS).text for i in infos] == ["sw-TZ", "en-US"]
    assert "Onyo" in infos[0].find("c:headline", NS).text
    assert infos[0].find("c:severity", NS).text == "Severe"
