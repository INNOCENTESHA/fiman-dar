"""Build Common Alerting Protocol (CAP 1.2) messages, in Swahili and English.

CAP lets FIMAN alerts be consumed by TMA, the national disaster office, cell
broadcast systems and aggregators such as the WMO Alert Hub.
"""

from __future__ import annotations

import datetime as dt
import uuid
from xml.etree import ElementTree as ET

CAP_NS = "urn:oasis:names:tc:emergency:cap:1.2"
ET.register_namespace("", CAP_NS)


def _el(parent, tag, text=None):
    e = ET.SubElement(parent, f"{{{CAP_NS}}}{tag}")
    if text is not None:
        e.text = str(text)
    return e


def _cap_time(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone(dt.timedelta(hours=3))).isoformat(timespec="seconds")


def build_alert(
    level: dict,
    zone_name: str,
    polygon: list[tuple[float, float]],
    texts: dict[str, dict[str, str]],
    sender: str = "fiman@example.org",
    status: str = "Exercise",
    sent: dt.datetime | None = None,
    expires_hours: int = 24,
) -> str:
    """Return CAP XML. `polygon` is a closed ring of (lat, lon) pairs per the CAP spec.

    `status` defaults to "Exercise" so nothing is treated as a real warning until
    the issuing authority switches it to "Actual".
    """
    sent = sent or dt.datetime.now(dt.timezone.utc)
    alert = ET.Element(f"{{{CAP_NS}}}alert")
    _el(alert, "identifier", f"fiman-{uuid.uuid4()}")
    _el(alert, "sender", sender)
    _el(alert, "sent", _cap_time(sent))
    _el(alert, "status", status)
    _el(alert, "msgType", "Alert")
    _el(alert, "scope", "Public")
    for lang in ("sw-TZ", "en-US"):
        key = lang[:2]
        info = _el(alert, "info")
        _el(info, "language", lang)
        _el(info, "category", "Met")
        _el(info, "event", texts[key]["event"])
        _el(info, "responseType", "Evacuate" if level["code"] == "evacuate" else "Prepare")
        _el(info, "urgency", level["urgency"])
        _el(info, "severity", level["severity"])
        _el(info, "certainty", "Likely")
        _el(info, "expires", _cap_time(sent + dt.timedelta(hours=expires_hours)))
        _el(info, "senderName", "FIMAN Dar es Salaam")
        _el(info, "headline", texts[key]["headline"])
        _el(info, "description", texts[key]["description"])
        _el(info, "instruction", texts[key]["instruction"])
        area = _el(info, "area")
        _el(area, "areaDesc", zone_name)
        _el(area, "polygon", " ".join(f"{lat},{lon}" for lat, lon in polygon))
    return ET.tostring(alert, encoding="unicode", xml_declaration=True)
