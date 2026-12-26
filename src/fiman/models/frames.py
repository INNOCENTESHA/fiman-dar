"""Depth and water speed of the flood model, hour by hour, as small pictures the map can play.

Every saved step of LISFLOOD-FP becomes one PNG over the whole region in web-map coordinates
(EPSG:3857). The colours are numbers, not a picture to look at; web/flood.js reads them back:

    red    depth:         code = 100 * sqrt(metres), 0 = dry (steps of 1 cm at 0.25 m, 4 cm at 4 m)
    green  speed to east: code = 128 + 63 * sign * sqrt(m/s), up to 4 m/s
    blue   speed to north, the same way

so one file holds how deep the water is, how fast it moves and which way.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

R = 6378137.0
DEPTH_SCALE, SPEED_SCALE, SPEED_MAX = 100.0, 63.0, 4.0


def region(bbox: list[float], res_m: float) -> dict:
    """Grid of pixels that covers bbox [w, s, e, n], about res_m on the ground."""
    w, s, e, n = bbox
    px = res_m / math.cos(math.radians((s + n) / 2))
    x0, x1 = (math.radians(v) * R for v in (w, e))
    y0, y1 = (math.log(math.tan(math.pi / 4 + math.radians(v) / 2)) * R for v in (s, n))
    return {"x0": round(x0, 2), "y0": round(y1, 2), "pixel": round(px, 4),
            "width": math.ceil((x1 - x0) / px), "height": math.ceil((y1 - y0) / px)}


def window(reg: dict, core: list[float]) -> tuple[int, int, np.ndarray, np.ndarray]:
    """First row and column of the pixels whose centre lies in core, and those centres' lon and lat."""
    lon = np.degrees((reg["x0"] + (np.arange(reg["width"]) + 0.5) * reg["pixel"]) / R)
    y = reg["y0"] - (np.arange(reg["height"]) + 0.5) * reg["pixel"]
    lat = np.degrees(2 * np.arctan(np.exp(y / R)) - np.pi / 2)
    c = np.flatnonzero((lon >= core[0]) & (lon < core[2]))
    r = np.flatnonzero((lat >= core[1]) & (lat < core[3]))
    return int(r[0]), int(c[0]), lon[c], lat[r]


def centre_speed(vx: np.ndarray, vy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Speed to the east and to the north at cell centres.

    LISFLOOD-FP gives speeds on cell faces: Vx has one more column than the grid (positive to the
    east), Vy one more row (positive down the rows, so to the south).
    """
    vx, vy = np.nan_to_num(vx), np.nan_to_num(vy)
    return (vx[:, :-1] + vx[:, 1:]) / 2, -(vy[:-1] + vy[1:]) / 2


def encode(depth: np.ndarray, east: np.ndarray, north: np.ndarray, min_depth: float) -> np.ndarray:
    """uint8 array (3, rows, cols); everything shallower than min_depth is 0, 0, 0."""
    d = np.nan_to_num(depth)
    wet = d >= min_depth
    out = np.zeros((3, *d.shape), dtype="uint8")
    out[0] = np.where(wet, np.clip(np.rint(DEPTH_SCALE * np.sqrt(np.maximum(d, 0))), 1, 255), 0)
    for k, v in ((1, east), (2, north)):
        code = 128 + np.rint(SPEED_SCALE * np.sign(v) * np.sqrt(np.minimum(np.abs(v), SPEED_MAX)))
        out[k] = np.where(wet, code, 0)
    return out


def decode(code: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    d = (code[0] / DEPTH_SCALE) ** 2
    root = (code[1:].astype(float) - 128) / SPEED_SCALE
    v = np.where(code[0] > 0, np.sign(root) * root ** 2, 0)
    return d, v[0], v[1]


def downhill_share(level: np.ndarray, east: np.ndarray, north: np.ndarray, wet: np.ndarray) -> float | None:
    """Share of moving wet cells whose water runs towards the lower water level (check on directions)."""
    dy, dx = np.gradient(level)
    towards = -(east * dx) + north * dy  # rows run south, so level falls to the north when dy > 0
    ok = wet & (np.hypot(east, north) > 0.1) & (np.hypot(dx, dy) > 0.05)
    return round(float((towards[ok] > 0).mean()), 3) if ok.sum() >= 50 else None


def write_png(path: Path, code: np.ndarray) -> None:
    import rasterio

    with rasterio.open(path, "w", driver="PNG", width=code.shape[2], height=code.shape[1], count=3,
                       dtype="uint8", ZLEVEL=9) as dst:
        dst.write(code)
    path.with_name(path.name + ".aux.xml").unlink(missing_ok=True)


def merge(tile_dir: Path, reg: dict, out: Path) -> list[dict]:
    """Join the domains' frames (frames_*.npz) into one picture per hour; returns what was written."""
    parts = [np.load(p) for p in sorted(tile_dir.glob("frames_*.npz"))]
    hours = sorted({int(h) for p in parts for h in p["hours"]})
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for h in hours:
        full = np.zeros((3, reg["height"], reg["width"]), dtype="uint8")
        for p in parts:
            k = np.flatnonzero(p["hours"] == h)
            if k.size:
                part = p[f"h{h}"]
                r, c = int(p["row"]), int(p["col"])
                at = full[:, r:r + part.shape[1], c:c + part.shape[2]]
                at[:, part[0] > 0] = part[:, part[0] > 0]  # the boxes around the basins overlap
        name = f"h{h:03d}.png"
        write_png(out / name, full)
        done.append({"hour": h, "file": name})
    return done
