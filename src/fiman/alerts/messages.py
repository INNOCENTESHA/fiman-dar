"""Swahili-first alert wording. Keep SMS under 160 GSM characters where possible."""

from __future__ import annotations

SMS_SW = {
    "watch": "TAHADHARI YA MAFURIKO {zone}: Mvua kubwa inatarajiwa. Fuatilia taarifa za TMA na kaa mbali na mabonde.",
    "warning": "ONYO LA MAFURIKO {zone}: Maji yanaongezeka. Jiandae kuhama, linda nyaraka na usivuke maji yanayotiririka.",
    "evacuate": "HAMA SASA {zone}: Mafuriko makubwa. Nenda sehemu ya juu mara moja. Fuata maelekezo ya viongozi wa Serikali za Mitaa.",
}

CAP_TEXT = {
    "sw": {
        "event": "Mafuriko",
        "headline": "{level_sw}: Mafuriko {zone}",
        "description": "Ramani ya satelaiti inaonyesha takriban km² {area} zimefurika na watu {people} wako hatarini.",
        "instruction": "Kaa mbali na mto Msimbazi na mabonde. Fuata maelekezo ya mamlaka.",
    },
    "en": {
        "event": "Flood",
        "headline": "{level_en}: Flooding in {zone}",
        "description": "Satellite mapping shows about {area} km² flooded and {people} people exposed.",
        "instruction": "Keep away from the Msimbazi river and valleys. Follow official instructions.",
    },
}


def sms_text(level_code: str, zone: str) -> str:
    return SMS_SW[level_code].format(zone=zone)


def cap_texts(level: dict, zone: str, area_km2: float, people: int) -> dict[str, dict[str, str]]:
    values = {
        "level_sw": level["sw"], "level_en": level["en"], "zone": zone,
        "area": f"{area_km2:.1f}", "people": f"{people:,}",
    }
    return {lang: {k: v.format(**values) for k, v in t.items()} for lang, t in CAP_TEXT.items()}
