"""One map of flood-prone areas: height above the nearest river, plus water that satellites keep seeing.

    python -m fiman.library.prone --history web/data/flood_history/history.npz \
        --survey dar_es_salaam_historical_flood_extent.json
    python -m fiman.library.prone --region pemba --history history.npz     # writes web/prone/pemba/

The map covers whole river basins, from ridge to sea (`fiman.library.basins`). `history` holds the count of
rainy seasons in which Sentinel-1 saw new water (`fiman.flood_mapping.history`). The survey is the household
survey of the Climate Risk Database (CC BY 4.0, see docs/flood-prone.md). It only checks the classes and does
not shape them; the page gets totals, never single homes.

Writes web/prone/prone.png and prone-large.png (one colour per class; the second is the Ruvu, on a coarser
grid), prone.json (their corners, and the survey totals) and the outlines and
rivers of basins that have no flood-flow estimate (basins.geojson, basin-rivers.geojson), and the area of all
basins together (region.geojson), which the page cuts satellite rain to. Also
writes the flood model's domains, config/flood_domains.geojson. Needs the output of
`python -m fiman.catchments.build`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy import ndimage

from fiman import config
from fiman.library import basins

STAGES_M = (5.0, 3.0, 1.0)  # class 1, 2, 3: at most this far above the nearest river
RADAR = 4                   # class 4: water in RADAR_SEASONS or more rainy seasons, outside class 2 and 3
RADAR_SEASONS = 2
UNCHECKED = 5               # class 5: no river to measure from, so not checked (this is not "safe")
UNCHECKED_KM2 = 0.1         # smaller patches are left blank
EDGE_JUMP, EDGE_KM = 10, 1.2  # false water lines up along the edge of a radar picture
COLOURS = ("#ffffff", "#fbd38a", "#ee8a3a", "#b3243a", "#6a4bb0", "#8a939c")


def near_edge(seen: np.ndarray, cell_m: float) -> np.ndarray:
    """Cells near a line where the number of pictures jumps, that is, near the edge of a picture."""
    seen = seen.astype("int32")
    jump = ndimage.maximum_filter(seen, 3) - ndimage.minimum_filter(seen, 3) >= EDGE_JUMP
    return ndimage.distance_transform_edt(~jump) * cell_m <= EDGE_KM * 1000 if jump.any() else jump


def large(mask: np.ndarray, cell_m: float) -> np.ndarray:
    """The mask without patches smaller than UNCHECKED_KM2."""
    label, n = ndimage.label(mask)
    return mask & (np.bincount(label.ravel(), minlength=n + 1) * cell_m**2 >= UNCHECKED_KM2 * 1e6)[label]


def combine(stages: list[np.ndarray], radar: np.ndarray, no_river: np.ndarray | None = None) -> np.ndarray:
    """stages: masks in the order of STAGES_M, each inside the one before."""
    out = np.zeros(radar.shape, dtype="uint8")
    if no_river is not None:
        out[no_river] = UNCHECKED
    for k, mask in enumerate(stages, start=1):
        out[mask] = k
    out[radar & ((out < 2) | (out == UNCHECKED))] = RADAR
    return out


def survey_totals(features: list[dict], classes: np.ndarray, transform) -> list[dict]:
    """For classes 0 to 3: homes asked, and homes that had ever been flooded."""
    from pyproj import Transformer

    homes = [(*f["geometry"]["coordinates"][:2], f["properties"]["experience"] == "yes") for f in features
             if f["geometry"] and f["properties"]["experience"] in ("yes", "no")]
    lon, lat, wet = (np.array(v) for v in zip(*homes, strict=True))
    x, y = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True).transform(lon, lat)
    col, row = (np.floor(v).astype(int) for v in ~transform * (x, y))
    k = classes[row, col]
    return [{"class": c, "homes": int((k == c).sum()), "flooded": int((wet & (k == c)).sum())}
            for c in range(4)]


def web_grid(part: dict, cell_m: float):
    """The web map's grid for one set of basins: its transform, its corners, and a function that puts a
    raster on it."""
    from affine import Affine
    from rasterio import warp

    src = {"src_transform": part["transform"], "src_crs": "EPSG:4326"}
    rows, cols = part["hand"].shape
    west, north = part["transform"] * (0, 0)
    east, south = part["transform"] * (cols, rows)
    x0, y0, x1, y1 = warp.transform_bounds("EPSG:4326", "EPSG:3857", west, south, east, north)
    w, h = round((x1 - x0) / cell_m), round((y1 - y0) / cell_m)
    grid = Affine((x1 - x0) / w, 0, x0, 0, -(y1 - y0) / h, y1)
    to = {"dst_transform": grid, "dst_crs": "EPSG:3857"}

    def moved(a, how, **kw):
        out = np.full((h, w), kw.pop("fill", 0), dtype=a.dtype)
        return warp.reproject(a, out, **{**src, **kw}, **to, resampling=how)[0]

    return grid, [[south, west], [north, east]], moved


def height_on(moved, part: dict) -> np.ndarray:
    from rasterio import warp

    return moved(part["hand"], warp.Resampling.bilinear, fill=np.nan, src_nodata=np.nan, dst_nodata=np.nan)


def picture(part: dict, wet: dict, cell_m: float) -> dict:
    """Classes of one set of basins on a web map grid, with and without what the radar saw."""
    from rasterio import warp

    grid, bounds, moved = web_grid(part, cell_m)
    land = moved(part["land"].astype("uint8"), warp.Resampling.nearest) > 0
    hand = height_on(moved, part)
    radar = moved(wet["mask"].astype("uint8"), warp.Resampling.max, src_transform=wet["transform"],
                  src_crs=wet["crs"]) > 0
    stages = [land & (hand <= s) for s in STAGES_M]
    no_river = large(land & ~np.isfinite(hand), cell_m)
    return {"transform": grid, "bounds": bounds,
            "height": combine(stages, np.zeros(land.shape, dtype=bool)),
            "classes": combine(stages, radar & land, no_river)}


def save(path: Path, classes: np.ndarray) -> None:
    import rasterio

    shape = {"width": classes.shape[1], "height": classes.shape[0], "count": 1, "dtype": "uint8"}
    with rasterio.open(path, "w", driver="PNG", **shape) as png:
        png.write(classes, 1)
        png.write_colormap(1, {k: (*(int(c[i:i + 2], 16) for i in (1, 3, 5)), 255 if k else 0)
                               for k, c in enumerate(COLOURS)})


def build(ground: dict, history: Path, survey: Path | None, out: Path) -> dict:
    """`ground` comes from `fiman.library.basins.build`."""
    from affine import Affine

    with np.load(history) as z:
        a = Affine(*z["affine"])
        wet = {"mask": (z["seasons_wet"] >= RADAR_SEASONS) & ~near_edge(z["seen"], abs(a.a)),
               "transform": a, "crs": str(z["crs"])}
    out.mkdir(parents=True, exist_ok=True)
    fine = picture(ground["fine"], wet, 40)
    parts = [("prone.png", fine)]
    if ground["coarse"]:
        parts.append(("prone-large.png", picture(ground["coarse"], wet, 100)))
    for name, part in parts:
        save(out / name, part["classes"])
    info = {"pictures": [{"file": name, "bounds": part["bounds"]} for name, part in parts],
            "colours": COLOURS[1:], "stages_m": STAGES_M, "radar_seasons": RADAR_SEASONS}
    if survey:
        homes = json.loads(survey.read_text(encoding="utf-8"))["features"]
        info["survey"] = survey_totals(homes, fine["height"], fine["transform"])
    (out / "prone.json").write_text(json.dumps(info) + "\n", encoding="utf-8")
    return info


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.library.prone", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("--survey", type=Path)
    p.add_argument("--region", choices=config.REGIONS, default=config.MAINLAND)
    p.add_argument("--catchments", type=Path)
    p.add_argument("--out-dir", type=Path)
    args = p.parse_args(argv)
    args.catchments = args.catchments or config.web_folder("catchments", args.region)
    args.out_dir = args.out_dir or config.web_folder("prone", args.region)
    ground = basins.build(args.region)
    known = json.loads((args.catchments / "catchments.geojson").read_text(encoding="utf-8"))["features"]
    cfg = config.region_settings("basins", args.region)
    outlines = basins.outlines(ground, known, cfg)
    rivers = basins.other_rivers(ground, known, outlines["features"])
    rivers["features"] += basins.traced_rivers(ground, cfg)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name, data in (("basins", outlines), ("basin-rivers", rivers),
                       ("region", basins.shown(ground, known, outlines["features"]))):
        (args.out_dir / f"{name}.geojson").write_text(json.dumps(data) + "\n", encoding="utf-8")
    if args.region == config.MAINLAND:  # an island is one domain, made from its region.geojson
        (config.CONFIG_DIR / "flood_domains.geojson").write_text(
            json.dumps(basins.domains(ground, cfg)) + "\n", encoding="utf-8")
    print(json.dumps(build(ground, args.history, args.survey, args.out_dir)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
