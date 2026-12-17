"""Impact tables per stage: buildings, roads and critical facilities (pure functions)."""

from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np


def flood_stage_at(hand: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """HAND value (m) at each pixel; NaN outside the grid or the basin."""
    rows = np.asarray(rows, dtype=int)
    cols = np.asarray(cols, dtype=int)
    out = np.full(rows.shape, np.nan, dtype="float32")
    ok = (rows >= 0) & (rows < hand.shape[0]) & (cols >= 0) & (cols < hand.shape[1])
    out[ok] = hand[rows[ok], cols[ok]]
    return out


def count_by_stage(first_flood_m: np.ndarray, stages: Iterable[float]) -> list[int]:
    """How many items are flooded at or below each stage."""
    v = first_flood_m[np.isfinite(first_flood_m)]
    return [int((v <= s).sum()) for s in stages]


def length_by_stage(first_flood_m: np.ndarray, lengths_m: np.ndarray, stages: Iterable[float]) -> list[float]:
    ok = np.isfinite(first_flood_m)
    return [round(float(lengths_m[ok & (first_flood_m <= s)].sum()) / 1000, 2) for s in stages]


def polyline_length_m(xs: np.ndarray, ys: np.ndarray) -> float:
    return float(np.hypot(np.diff(xs), np.diff(ys)).sum()) if len(xs) > 1 else 0.0


def road_first_flood(hand_values_per_road: list[np.ndarray]) -> np.ndarray:
    """A road segment floods when its lowest vertex (in HAND terms) is reached."""
    return np.array([np.nanmin(v) if np.isfinite(v).any() else math.nan for v in hand_values_per_road],
                    dtype="float32")


def stage_table(stages, area_km2, buildings, roads_km, major_roads_km, facilities) -> list[dict]:
    return [
        {"stage_m": s, "area_km2": a, "buildings": b, "roads_km": r, "major_roads_km": m, "facilities": f}
        for s, a, b, r, m, f in zip(stages, area_km2, buildings, roads_km, major_roads_km, facilities,
                                    strict=True)
    ]
