"""Turn an observed value into an alert level using the configured thresholds."""

from __future__ import annotations

ORDER = ("watch", "warning", "evacuate")


def level_for(thresholds: dict[str, float], value: float | None) -> str | None:
    """Return the highest level whose threshold is met, or None."""
    if value is None:
        return None
    reached = None
    for code in ORDER:
        if code in thresholds and value >= thresholds[code]:
            reached = code
    return reached


def highest(*levels: str | None) -> str | None:
    ranked = [lv for lv in levels if lv in ORDER]
    return max(ranked, key=ORDER.index) if ranked else None
