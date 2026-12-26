"""Whole river basins, from ridge to sea, and the height of their ground above the nearest river.

A square map cuts rivers off where the paper ends. Here the terrain window is large enough to hold every
river that reaches the area of interest, and only whole basins are kept. A basin that touches the edge of
the window would be cut, so it is left out (the Rufiji, which only touches the south-west corner).

`python -m fiman.library.prone` uses this for the flood-prone map and for `basins.geojson`.
"""

from __future__ import annotations

import sys

import numpy as np

from fiman import config
from fiman.library import hand, overture, streams

NODATA = -9999.0


def terrain(bbox):
    """Copernicus GLO-30 on one grid of 1 arc second; the sea is NODATA."""
    from rasterio.merge import merge

    from fiman.catchments.build import dem_tiles

    dem, tr = merge(dem_tiles(bbox), bounds=bbox)
    return np.where(dem[0] <= 0, NODATA, dem[0]).astype("float32"), tr


def window(box, tr, shape) -> tuple[slice, slice]:
    """Rows and columns of a [west, south, east, north] box, cut at the grid."""
    w, s, e, n = box
    rows = [int(np.clip(round((y - tr.f) / tr.e), 0, shape[0])) for y in (n, s)]
    cols = [int(np.clip(round((x - tr.c) / tr.a), 0, shape[1])) for x in (w, e)]
    return slice(*rows), slice(*cols)


def whole(label: np.ndarray, tr, aoi: dict) -> np.ndarray:
    """Numbers of the basins that reach the area of interest, are complete, and are not in a left-out box."""
    keep = np.zeros(int(label.max()) + 1, dtype=bool)
    keep[np.unique(label[window(aoi["bbox"], tr, label.shape)])] = True
    for side in (label[0], label[-1], label[:, 0], label[:, -1]):
        keep[np.unique(side)] = False
    for box in aoi.get("exclude_boxes", []):
        keep[np.unique(label[window(box, tr, label.shape)])] = False
    keep[0] = False  # the sea
    return np.flatnonzero(keep)


def crop(mask: np.ndarray, pad: int = 3) -> tuple[slice, slice]:
    """The smallest window around the mask, with a few cells of margin."""
    out = []
    for axis in (1, 0):
        at = np.flatnonzero(mask.any(axis=axis))
        out.append(slice(max(int(at[0]) - pad, 0), int(at[-1]) + pad + 1))
    return out[0], out[1]


def coarser(dem: np.ndarray, tr, n: int):
    """Mean height of n x n blocks. A block counts as land when at least half of it is."""
    rows, cols = dem.shape[0] // n, dem.shape[1] // n
    a = dem[:rows * n, :cols * n].reshape(rows, n, cols, n)
    land = a != NODATA
    count = land.sum(axis=(1, 3))
    mean = np.where(land, a, 0).sum(axis=(1, 3)) / np.maximum(count, 1)
    return np.where(2 * count >= n * n, mean, NODATA).astype("float32"), tr * tr.scale(n)


def heights(dem: np.ndarray, tr, mask: np.ndarray, lines, cfg: dict, n: int = 1) -> dict:
    """Height above the nearest river inside the mask, with the transform of its (cropped) grid.

    The land around the mask stays in the terrain: without it, the ridges would count as a coast that
    water can run off."""
    rows, cols = crop(mask, 100)
    z, inside, at = dem[rows, cols], mask[rows, cols], tr * tr.translation(cols.start, rows.start)
    if n > 1:
        inside = coarser(np.where(inside, 1.0, NODATA), at, n)[0] != NODATA
        z, at = coarser(z, at, n)
    mapped = streams.cells(lines, z.shape, at)
    h = hand.compute(z, at, None, None, 0, cfg["stream_min_area_km2"], mapped, cfg["burn_streams_m"],
                     cfg["mapped_stream_min_area_km2"])
    land = h["basin"] & inside
    out = {"hand": np.where(land, h["hand"], np.nan).astype("float32"), "land": land, "transform": at}
    if cfg.get("draw_traced"):
        out["traced"] = [f["geometry"] for f in h["flw"].streams(h["streams"] & inside)]
    return out


def traced_rivers(ground: dict, cfg: dict) -> list[dict]:
    """The river courses that come from the terrain alone, for the map of a region where OpenStreetMap has
    few rivers. What runs beside a mapped river, or in an area without streams, is left out."""
    import shapely
    from shapely.geometry import Polygon, mapping, shape

    beside = 0.0015  # degrees, about 170 m
    known = [v["geometry"].buffer(beside) for v in ground["ways"]]
    area = shapely.union_all(known + [Polygon(ring) for ring in cfg.get("no_streams", [])])
    lines = [shape(g).difference(area) for g in ground["fine"].get("traced", [])]
    line = shapely.union_all([g.simplify(0.0002) for g in lines if g.length > 0.002])
    if line.is_empty:
        return []
    return [{"type": "Feature", "geometry": mapping(shapely.set_precision(line, 0.00001)),
             "properties": {"catchment": None, "class": "traced", "name": None}}]


def without_streams(part: dict, areas: list) -> dict:
    """No height above a river inside `areas` (rings of lon/lat): porous ground where rain sinks in, so that
    the rivers a terrain model draws there do not exist."""
    from rasterio.features import rasterize

    if areas:
        shapes = [{"type": "Polygon", "coordinates": [[*ring, ring[0]]]} for ring in areas]
        dry = rasterize(shapes, out_shape=part["hand"].shape, transform=part["transform"]) > 0
        part["hand"][dry] = np.nan
    return part


def build(region: str = config.MAINLAND) -> dict:
    """The basins, and height above the nearest river: `fine` for all but the largest, `coarse` for those."""
    import pyflwdir

    cfg, aoi = config.region_settings("basins", region), config.load_aoi(region)
    dem, tr = terrain(cfg["terrain_bbox"])
    ways = overture.waterways(cfg["terrain_bbox"], overture.latest_release())
    lines = [v["geometry"] for v in ways]
    mapped = streams.cells(lines, dem.shape, tr) & (dem != NODATA)
    flw = pyflwdir.from_dem(streams.burn(dem, mapped, cfg["burn_streams_m"]), nodata=NODATA, transform=tr,
                            latlon=True, outlets="edge")
    label = flw.basins().astype("int32")
    del flw
    ids = whole(label, tr, aoi)
    lat = tr.f + (np.arange(dem.shape[0]) + 0.5) * tr.e
    km2 = np.cos(np.radians(lat)) * abs(tr.a * tr.e) * 111.32 * 110.6  # of one cell, by row
    size = np.zeros(int(label.max()) + 1)
    for r in range(dem.shape[0]):
        size += np.bincount(label[r], minlength=len(size)) * km2[r]
    print(f"{len(ids)} whole basins, {size[ids].sum():.0f} km2", file=sys.stderr)
    big = ids[size[ids] >= cfg["coarse_from_km2"]]
    return {"label": label, "transform": tr, "ids": ids, "km2": size, "ways": ways,
            "fine": without_streams(heights(dem, tr, np.isin(label, np.setdiff1d(ids, big)), lines, cfg),
                                    cfg.get("no_streams", [])),
            "coarse": heights(dem, tr, np.isin(label, big), lines, cfg, 3) if big.size else None}


def outlines(ground: dict, catchments: list[dict], cfg: dict) -> dict:
    """Outline, size and name of each whole basin of `outline_min_km2` or more that has no flood-flow
    estimate. `catchments` are the features of catchments.geojson, which have one."""
    from rasterio.features import shapes
    from shapely.geometry import mapping, shape

    label, tr = ground["label"], ground["transform"]
    has = set()
    for f in catchments:  # the basin under most of the catchment
        p = shape(f["geometry"]).representative_point()
        has.add(int(label[int((p.y - tr.f) / tr.e), int((p.x - tr.c) / tr.a)]))
    names = {int(label[int((n["lat"] - tr.f) / tr.e), int((n["lon"] - tr.c) / tr.a)]): n
             for n in cfg["names"]}
    feats = []
    for i in ground["ids"]:
        if ground["km2"][i] < cfg["outline_min_km2"] or i in has:
            continue
        rows, cols = crop(label == i)
        at, mask = tr * tr.translation(cols.start, rows.start), label[rows, cols] == i
        polys = [shape(s) for s, v in shapes(mask.astype("uint8"), mask=mask, transform=at) if v]
        line = max(polys, key=lambda p: p.area).simplify(0.0008)
        ring = [[round(x, 4), round(y, 4)] for x, y in mapping(line)["coordinates"][0]]
        n = names.get(int(i), {})
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                      "properties": {"id": n.get("id", f"basin-{i}"), "name": n.get("name"), "part_of": None,
                                     "area_km2": round(float(ground["km2"][i]))}})
    return {"type": "FeatureCollection", "features": feats}


def region(ground: dict):
    """One shape around all whole basins, to cut the rivers with."""
    import shapely
    from rasterio.features import shapes

    a, tr = coarser(np.where(np.isin(ground["label"], ground["ids"]), 1.0, NODATA), ground["transform"], 3)
    mask = a != NODATA
    return shapely.union_all([shapely.geometry.shape(s) for s, v in shapes(mask.astype("uint8"), mask=mask,
                                                                           transform=tr) if v])


def shown(ground: dict, catchments: list[dict], outlines: list[dict]) -> dict:
    """The area of all whole basins, with exactly the outlines that the map draws. Layers are cut to it."""
    from shapely import set_precision, union_all
    from shapely.geometry import mapping, shape

    drawn = union_all([shape(f["geometry"]).buffer(0) for f in catchments + outlines])
    # What is left are the small coastal basins, which have no outline of their own.
    rest = region(ground).difference(drawn).simplify(0.0008)
    area = set_precision(union_all([drawn, rest]).buffer(0.00005, join_style="mitre"), 0.0001)
    return {"type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {}, "geometry": mapping(area)}]}


def other_rivers(ground: dict, catchments: list[dict], basins: list[dict]) -> dict:
    """The mapped rivers of the whole basins, without those of the catchments (rivers.geojson has them)."""
    from shapely import union_all
    from shapely.geometry import shape

    from fiman.catchments.build import rivers

    area = region(ground).difference(union_all([shape(f["geometry"]) for f in catchments]))
    return rivers([{**v, "geometry": v["geometry"].intersection(area)} for v in ground["ways"]
                   if v["geometry"].intersects(area)], basins)


def domains(ground: dict, cfg: dict) -> dict:
    """Flood-model domains: whole basins that run together, with every small basin in the nearest one."""
    from rasterio.features import shapes
    from scipy import ndimage
    from shapely.geometry import mapping, shape

    label, tr = ground["label"], ground["transform"]
    rows, cols = crop(np.isin(label, ground["ids"]))
    label, tr = label[rows, cols], tr * tr.translation(cols.start, rows.start)
    owner = np.zeros(len(ground["km2"]), dtype="uint8")
    for k, d in enumerate(cfg["domains"], start=1):
        for lon, lat in d["points"]:
            i = int(label[int((lat - tr.f) / tr.e), int((lon - tr.c) / tr.a)])
            if i not in ground["ids"] or ground["km2"][i] < 20 or owner[i]:
                raise ValueError(f"domain {d['id']}: no basin of its own at {lon}, {lat}")
            owner[i] = k
    small = [i for i in ground["ids"] if not owner[i] and ground["km2"][i] < cfg["coarse_from_km2"]]
    near = ndimage.distance_transform_edt(owner[label] == 0, return_distances=False, return_indices=True)
    at = ndimage.maximum_position(label > 0, label, small)
    for i, (r, c) in zip(small, at, strict=True):
        owner[i] = owner[label[near[0][r, c], near[1][r, c]]]
    area = owner[label]
    feats = []
    for k, d in enumerate(cfg["domains"], start=1):
        polys = [shape(s).simplify(0.0003) for s, v in shapes(area, mask=area == k, transform=tr) if v]
        rings = [[[round(x, 4), round(y, 4)] for x, y in mapping(p)["coordinates"][0]] for p in polys
                 if p.area > 1e-6]
        feats.append({"type": "Feature",
                      "geometry": {"type": "MultiPolygon", "coordinates": [[r] for r in rings]},
                      "properties": {"id": d["id"], "resolution_m": d["resolution_m"],
                                     "area_km2": round(float(ground["km2"][owner == k].sum()))}})
    return {"type": "FeatureCollection", "features": feats}
