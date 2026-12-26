"""New water seen by the radar in the river basins outside the city's box.

The box of `config/aoi` was drawn around Dar es Salaam, but rivers do not stop there: the Ruvu comes from
200 km inland. This maps the rest of the whole basins (web/prone/region.geojson) in tiles, with the same
change detection. In every tile the newest pass comes first, and older passes of the same window fill in
what it did not cover, because one pass rarely covers all basins.

The ground there rises to over 2,000 m, so the height limit that suits the city's floodplains does not
work. Water counts on flood-prone ground instead: at most 5 m above the nearest river (web/prone).

An island is mapped the same way as a whole, but with the city's height limit: on Unguja much flood-prone
ground has no river to measure from.
"""

from __future__ import annotations

import copy
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

import numpy as np

from fiman import config
from fiman.flood_mapping import pc

PRONE = config.web_folder("prone")
PRONE_CLASSES = (1, 2, 3, 4)  # see fiman.library.prone; 5 is "not checked"
ENOUGH = 0.995                # share of a tile that must be seen before older passes are left alone


@cache
def region(name: str = config.MAINLAND):
    from shapely import union_all
    from shapely.geometry import shape

    path = config.web_folder("prone", name) / "region.geojson"
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    return union_all([shape(f["geometry"]) for f in features])


def inside(area, affine, crs: str, shape: tuple[int, int]) -> np.ndarray:
    """True for grid cells whose centre lies in `area` (lon/lat)."""
    from pyproj import Transformer
    from rasterio.features import rasterize
    from shapely.ops import transform

    if area.is_empty:
        return np.zeros(shape, dtype=bool)
    to_grid = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
    shapes = [transform(to_grid, area)]
    return rasterize(shapes, out_shape=shape, transform=affine, dtype="uint8").astype(bool)


def tiles(area, size: float) -> list[tuple[float, float, float, float]]:
    """Boxes of `size` degrees that touch `area`."""
    from shapely.geometry import box

    w, s, e, n = area.bounds
    out = [(round(x * size, 6), round(y * size, 6), round((x + 1) * size, 6), round((y + 1) * size, 6))
           for y in range(math.floor(s / size), math.ceil(n / size))
           for x in range(math.floor(w / size), math.ceil(e / size))]
    return [t for t in out if area.intersection(box(*t)).area > 0]


def prone(affine, crs: str, shape: tuple[int, int], folder: Path = PRONE) -> np.ndarray:
    """True on flood-prone ground, read from the published pictures."""
    import rasterio
    from rasterio import warp
    from rasterio.transform import from_bounds

    out = np.zeros(shape, dtype=bool)
    for p in json.loads((folder / "prone.json").read_text(encoding="utf-8"))["pictures"]:
        (south, west), (north, east) = p["bounds"]
        with rasterio.open(folder / p["file"]) as png:
            low = np.isin(png.read(1), PRONE_CLASSES).astype("uint8")
        corners = warp.transform_bounds("EPSG:4326", "EPSG:3857", west, south, east, north)
        got = np.zeros(shape, dtype="uint8")
        warp.reproject(low, got, src_transform=from_bounds(*corners, low.shape[1], low.shape[0]),
                       src_crs="EPSG:3857", dst_transform=affine, dst_crs=crs,
                       resampling=warp.Resampling.nearest)
        out |= got.astype(bool)
    return out


def passes(items: list) -> list[list]:
    """The pictures of each pass (one orbit on one day), newest first."""
    out: dict[tuple, list] = {}
    for it in items:
        out.setdefault((it.datetime.date(), it.properties.get("sat:relative_orbit")), []).append(it)
    return [out[k] for k in sorted(out, key=lambda k: k[0], reverse=True)]


def thinned(items: list, most: int) -> list:
    """Pictures of at most `most` days, spread over the season."""
    days = sorted({it.datetime.date() for it in items})
    keep = set(days[:: max(1, -(-len(days) // most))])
    return [it for it in items if it.datetime.date() in keep]


def tile(box, area, event, baseline, cfg: dict) -> dict | None:
    """New water in one tile. `area` is the part of the basins to report on."""
    from shapely.geometry import box as rectangle

    c = cfg["planetary_computer"]
    wide, cat = c["rest_of_basins"], pc.catalog()
    res = wide["resolution_m"]
    part = area.intersection(rectangle(*box))
    dry = pc.search(cat, c["collection"], box, baseline)
    water = seen = wanted = affine = None
    times = []
    for pictures in passes(pc.search(cat, c["collection"], box, event)):
        orbit = pictures[0].properties.get("sat:relative_orbit")
        base = [i for i in dry if i.properties.get("sat:relative_orbit") == orbit]
        if not base:
            continue
        got, valid, grid, _ = pc.change(cat, pictures, thinned(base, wide["dry_pictures"]), box, res, cfg)
        if water is None:
            affine = grid.affine
            wanted = inside(part, affine, str(grid.crs), got.shape)
            water, seen = np.zeros(got.shape, dtype=bool), np.zeros(got.shape, dtype=bool)
        new = valid & wanted & ~seen
        if new.any():
            water |= got & new
            seen |= new
            times += [i.datetime.strftime("%Y-%m-%dT%H:%M:%SZ") for i in pictures]
        if seen.sum() >= ENOUGH * wanted.sum():
            break
    if water is None:
        return None
    if c["max_elevation_m"] is None:
        water &= prone(affine, c["crs"], water.shape)
    return {"water": water, "seen": int(seen.sum()), "affine": affine, "times": times}


def tried(box, *args) -> dict | None:
    """A tile that fails twice stays unseen, so that one bad download does not lose the whole map."""
    for left in (1, 0):
        try:
            return tile(box, *args)
        except Exception as err:  # noqa: BLE001 - many kinds of network and raster errors
            print(f"tile {box} failed, {left} tries left: {err}", file=sys.stderr)
    return None


def run(event: config.DateWindow, baseline: config.DateWindow, aoi: dict, cfg: dict) -> dict:
    from shapely.geometry import box as rectangle

    cfg = copy.deepcopy(cfg)
    c = cfg["planetary_computer"]
    wide = c["rest_of_basins"]
    res, crs = wide["resolution_m"], c["crs"]
    # The same smallest area as in the city's box, on larger cells.
    small = cfg["detection"]["min_connected_pixels"] * (c["resolution_m"] / res) ** 2
    cfg["detection"]["min_connected_pixels"] = max(2, round(small))
    if aoi.get("island"):
        area = region(aoi["name"])
    else:
        area = region().difference(rectangle(*aoi["bbox"]))
        c["max_elevation_m"] = None  # flood-prone ground is used instead

    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda t: tried(t, area, event, baseline, cfg), tiles(area, wide["tile_deg"])))
    got = [g for g in got if g]
    cell_km2 = res * res / 1e6
    return {
        "flooded_area_km2": round(sum(int(g["water"].sum()) for g in got) * cell_km2, 1),
        "seen_area_km2": round(sum(g["seen"] for g in got) * cell_km2),
        "area_km2": round(area_km2(area, crs)),
        "scene_times": sorted({t for g in got for t in g["times"]}),
        "features": [f for g in got for f in pc.polygons(
            g["water"], g["affine"], crs, c["polygon_simplify_m"] * res / c["resolution_m"])["features"]],
    }


def area_km2(area, crs: str) -> float:
    from pyproj import Transformer
    from shapely.ops import transform

    return transform(Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform, area).area / 1e6
