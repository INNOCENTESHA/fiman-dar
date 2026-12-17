"""Configuration loading and date-window helpers (no cloud dependencies)."""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("FIMAN_CONFIG_DIR", REPO_ROOT / "config"))


def load_yaml(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_aoi(name: str) -> dict[str, Any]:
    return load_yaml(CONFIG_DIR / "aoi" / f"{name}.yaml")


def load_flood_config() -> dict[str, Any]:
    return load_yaml(CONFIG_DIR / "flood_mapping.yaml")


@dataclass(frozen=True)
class DateWindow:
    start: dt.date
    end: dt.date  # exclusive, as Earth Engine filterDate expects

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError(f"window end {self.end} must be after start {self.start}")

    def as_ee(self) -> tuple[str, str]:
        return self.start.isoformat(), self.end.isoformat()


def parse_date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def latest_event_window(today: dt.date, days: int = 12) -> DateWindow:
    """Window covering the last `days` days, one Sentinel-1A repeat cycle."""
    return DateWindow(today - dt.timedelta(days=days), today + dt.timedelta(days=1))


def dry_season_baseline(event_start: dt.date, months: tuple[int, int] = (6, 9)) -> DateWindow:
    """Dry-season window from the most recent dry season that ended before the event."""
    first, last = months

    def end_of(year: int) -> dt.date:  # exclusive end: first day after the last month
        return dt.date(year + 1, 1, 1) if last == 12 else dt.date(year, last + 1, 1)

    year = event_start.year if end_of(event_start.year) <= event_start else event_start.year - 1
    return DateWindow(dt.date(year, first, 1), end_of(year))
