"""Input and output files of LISFLOOD-FP, and the summary of the "What if heavy rain falls?" storms.

`fiman.models.forecast_flood` runs the model, for the live forecast, for past floods and for storms.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np

from fiman import config


def hyetograph(total_mm: float, hours: int, peak_hour: float, width_h: float) -> list[float]:
    """Hourly rain rates (mm/h) of a bell-shaped storm that sums to total_mm."""
    w = np.exp(-0.5 * ((np.arange(hours) + 0.5 - peak_hour) / width_h) ** 2)
    return [round(float(v), 4) for v in total_mm * w / w.sum()]


def bci_file(xmin: float, ymin: float, xmax: float, ymax: float) -> str:
    """Free outflow on all four edges of the domain."""
    return (f"N {xmin} {xmax} FREE\nS {xmin} {xmax} FREE\n"
            f"W {ymin} {ymax} FREE\nE {ymin} {ymax} FREE\n")


def par_file(name: str, run_s: int, infiltration_m_s: float) -> str:
    """Settings of one run. `initial_tstep` is also the longest time step the acceleration solver may take
    (user manual); it still shortens the step by itself where the water is deep (Courant condition)."""
    return "\n".join([
        "DEMfile dem.asc", "manningfile n.asc", f"rainfall {name}.rain", "bcifile domain.bci",
        f"resroot {name}", "dirroot out", f"sim_time {run_s}", "initial_tstep 10",
        f"saveint {run_s}", "massint 3600", f"infiltration {infiltration_m_s:.3e}",
        "acceleration", "elevoff", "depthoff", ""])


def open_rivers(dem: np.ndarray, sea: np.ndarray, river: np.ndarray) -> np.ndarray:
    """Terrain in which the mapped rivers (`river`: cells they cross) run downhill all the way.

    In a 30 m surface model, bridges, trees and embankments stand across the rivers like dams, and the model
    piled up metres of water behind them. Along each river, a cell higher than the one before it is lowered to
    the same level. The flood model moves water only through the four sides of a cell, so where a river steps
    diagonally, the lower of the two cells beside the step is opened too. Nothing else changes."""
    import pyflwdir

    r = river & ~sea
    burned = np.where(sea, -9999.0, np.where(r, dem - 20.0, dem)).astype("float32")
    flow = pyflwdir.from_dem(burned, nodata=-9999.0, latlon=False, outlets="edge")
    out, on, down = dem.copy(), r.ravel(), flow.idxs_ds
    z = out.ravel()  # a view: writes go to `out`
    order = flow.idxs_seq[::-1]  # from the springs to the mouths
    cols = dem.shape[1]
    for i in order[on[order]]:
        j = down[i]
        if not on[j] and not sea.flat[j]:
            continue
        if on[j]:
            z[j] = min(z[j], z[i])
        a, b = i // cols * cols + j % cols, j // cols * cols + i % cols  # the corner cells of a diagonal step
        if a not in (i, j) and not (sea.flat[a] or sea.flat[b]):
            k = a if z[a] <= z[b] else b
            z[k] = min(z[k], z[i])
    return out


def level_hollows(dem: np.ndarray, sea: np.ndarray, max_cells: float) -> np.ndarray:
    """Terrain with its small closed hollows filled to the level where they spill.

    A 30 m surface model has thousands of them (between trees and roofs, behind bridges). Water that rains in
    could never leave, so the model showed puddles that stay for days. Larger hollows are kept: they can be
    real, and hold floods."""
    import pyflwdir
    from scipy import ndimage

    ground = np.where(sea, -9999.0, dem).astype("float32")
    filled, _ = pyflwdir.dem.fill_depressions(ground, nodata=-9999.0, outlets="edge",
                                               connectivity=4)  # water leaves a cell through its sides only
    label, n = ndimage.label((filled > ground) & ~sea)
    size = np.bincount(label.ravel(), minlength=n + 1)
    small = (size <= max_cells) & (np.arange(n + 1) > 0)
    return np.where(small[label], filled, dem).astype("float32")


def write_asc(path: Path, arr: np.ndarray, xll: float, yll: float, cell: float, nodata=-9999.0) -> None:
    rows, cols = arr.shape
    head = (f"ncols {cols}\nnrows {rows}\nxllcorner {xll}\nyllcorner {yll}\n"
            f"cellsize {cell}\nNODATA_value {nodata}\n")
    with open(path, "w", encoding="ascii") as fh:
        fh.write(head)
        np.savetxt(fh, np.where(np.isfinite(arr), arr, nodata), fmt="%.3f")


def read_asc(path: Path) -> np.ndarray:
    with open(path, encoding="ascii") as fh:
        head = {}
        for _ in range(6):
            k, v = fh.readline().split()
            head[k.lower()] = float(v)
        arr = np.loadtxt(fh, dtype="float32").reshape(int(head["nrows"]), int(head["ncols"]))
    arr[arr == head.get("nodata_value", -9999)] = np.nan
    return arr


def classify(depth: np.ndarray, classes: list[float]) -> np.ndarray:
    """Depth class index (1..len(classes)) per cell, 0 where shallower than the first class."""
    out = np.zeros(depth.shape, dtype="uint8")
    d = np.nan_to_num(depth, nan=0.0)
    for i, c in enumerate(classes, start=1):
        out[d >= c] = i
    return out


def manning_grid(worldcover: np.ndarray, table: dict) -> np.ndarray:
    n = np.full(worldcover.shape, float(table["default"]), dtype="float32")
    for cls, val in table["classes"].items():
        n[worldcover == int(cls)] = float(val)
    return n


def depth_polygons(cls_grid: np.ndarray, affine, crs: str, classes: list[float], simplify_m: float) -> dict:
    from pyproj import Transformer
    from rasterio import features
    from shapely.geometry import mapping, shape
    from shapely.ops import transform

    to_wgs = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform
    feats = []
    from fiman.smooth import smooth_polygon

    cell = abs(affine.a)
    for geom, val in features.shapes(cls_grid, mask=cls_grid > 0, transform=affine):
        poly = smooth_polygon(shape(geom), cell, simplify=min(simplify_m, cell * 0.5))
        if poly.is_empty:
            continue
        i = int(val)
        upper = classes[i] if i < len(classes) else None
        g = json.loads(json.dumps(mapping(transform(to_wgs, poly))))
        feats.append({"type": "Feature", "geometry": g,
                      "properties": {"class": i, "min_m": classes[i - 1], "max_m": upper}})
    from fiman.library.__main__ import round_coords

    return round_coords({"type": "FeatureCollection", "features": feats})


def merge(out: Path) -> dict:
    """Combine the results of the storms (from parallel jobs) into model.json."""
    results = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("rain_*mm.json")]
    results.sort(key=lambda r: r["rain_24h_mm"])
    summary = make_summary(config.load_yaml(config.CONFIG_DIR / "models.yaml"), results)
    (out / "model.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def make_summary(cfg: dict, results: list[dict]) -> dict:
    lc = cfg["lisflood"]
    return {
        "model": "LISFLOOD-FP 8.2 (acceleration solver), runoff on grid, whole river basins",
        "terrain": "Copernicus GLO-30 at 60 or 90 m; friction from ESA WorldCover",
        "depth_classes_m": [float(c) for c in lc["depth_classes_m"]],
        "assumptions": {"storm": f"{lc['storm_hours']} h bell-shaped, peak at hour {lc['peak_hour']}, "
                                 "the same everywhere",
                        "ground": "normally wet (SCS condition II); curve number by land cover and soil",
                        "drains": "not modelled", "sea": "free outflow at the domain edge"},
        "scenarios": results,
        "caveat": "Terrain is a 30 m surface model resampled: buildings and trees are partly in it, "
                  "and drains and culverts are missing. Treat depths as indicative.",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
