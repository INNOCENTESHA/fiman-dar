"""Array-level Sentinel-1 change detection, shared by the account-free path.

Inputs are numpy arrays on the same grid; no cloud libraries are imported here so the
logic can be unit-tested.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage


def to_db(linear: np.ndarray) -> np.ndarray:
    out = np.full(linear.shape, np.nan, dtype="float32")
    ok = np.isfinite(linear) & (linear > 0)
    out[ok] = 10.0 * np.log10(linear[ok])
    return out


def despeckle(db: np.ndarray, radius_m: float, resolution_m: float) -> np.ndarray:
    size = max(3, int(round(2 * radius_m / resolution_m)) | 1)  # odd window
    filled = np.where(np.isfinite(db), db, np.nanmedian(db) if np.isfinite(db).any() else 0)
    out = ndimage.median_filter(filled, size=size)
    out[~np.isfinite(db)] = np.nan
    return out


def slope_deg(dem: np.ndarray, resolution_m: float) -> np.ndarray:
    gy, gx = np.gradient(dem.astype("float32"), resolution_m)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def detect(
    event_db: np.ndarray,
    baseline_db: np.ndarray,
    cfg: dict,
    resolution_m: float,
    dem: np.ndarray | None = None,
    water_occurrence: np.ndarray | None = None,
) -> np.ndarray:
    """Return a boolean flood mask."""
    det, masks = cfg["detection"], cfg["masks"]
    valid = np.isfinite(event_db) & np.isfinite(baseline_db)
    diff = np.where(valid, event_db - baseline_db, 0)
    flood = valid & (diff < det["diff_threshold_db"]) & (np.nan_to_num(event_db, nan=0) < det["max_event_db"])
    if water_occurrence is not None:
        flood &= np.nan_to_num(water_occurrence, nan=0) < masks["permanent_water_occurrence"]
    if dem is not None:
        flood &= slope_deg(dem, resolution_m) < masks["max_slope_deg"]
        pc = cfg.get("planetary_computer", {})
        if pc.get("max_elevation_m") is not None:
            flood &= np.nan_to_num(dem, nan=1e6) < pc["max_elevation_m"]
        if pc.get("min_elevation_m") is not None:
            flood &= np.nan_to_num(dem, nan=-1e6) >= pc["min_elevation_m"]
    return remove_small(flood, det["min_connected_pixels"])


def remove_small(mask: np.ndarray, min_pixels: int) -> np.ndarray:
    labels, n = ndimage.label(mask, structure=np.ones((3, 3)))
    if n == 0:
        return mask
    sizes = ndimage.sum(mask, labels, index=np.arange(1, n + 1))
    keep = np.zeros(n + 1, dtype=bool)
    keep[1:] = sizes >= min_pixels
    return keep[labels]


def fraction_within(mask: np.ndarray, rows: np.ndarray, cols: np.ndarray, radius_px: float) -> float:
    """Share of pixels within `radius_px` of (rows, cols) centre that are flooded."""
    r0, c0 = float(rows), float(cols)
    rr, cc = np.ogrid[: mask.shape[0], : mask.shape[1]]
    disk = (rr - r0) ** 2 + (cc - c0) ** 2 <= radius_px**2
    return float(mask[disk].mean()) if disk.any() else 0.0
