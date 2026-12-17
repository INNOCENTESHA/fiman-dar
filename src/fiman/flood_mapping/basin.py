"""Derive a river basin outline from HydroBASINS, in Earth Engine."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

HYDROBASINS = "WWF/HydroSHEDS/v1/Basins/hybas_{level}"


def upstream_ids(next_down: Mapping[int, int], outlet_id: int) -> set[int]:
    """Return the outlet sub-basin plus every sub-basin that drains into it.

    `next_down` maps HYBAS_ID -> NEXT_DOWN (the sub-basin it drains into).
    """
    children: dict[int, list[int]] = {}
    for basin, down in next_down.items():
        children.setdefault(down, []).append(basin)
    found: set[int] = set()
    stack = [outlet_id]
    while stack:
        current = stack.pop()
        if current in found:
            continue
        found.add(current)
        stack.extend(children.get(current, []))
    return found


def basin_geometry(aoi: dict, ee_module=None):
    """Build the basin geometry server-side. Only a small ID table comes back."""
    ee = ee_module or __import__("ee")
    west, south, east, north = aoi["bbox"]
    region = ee.Geometry.Rectangle([west, south, east, north])
    outlet = ee.Geometry.Point([aoi["outlet"]["lon"], aoi["outlet"]["lat"]])
    basins = ee.FeatureCollection(HYDROBASINS.format(level=aoi.get("hydrobasins_level", 12)))
    candidates = basins.filterBounds(region)

    # Snap the outlet to the nearest sub-basin (the river mouth can sit on the coast line).
    outlet_feature = ee.Feature(
        candidates.map(lambda f: f.set("dist", f.geometry().distance(outlet, 1)))
        .sort("dist")
        .first()
    )
    table = candidates.reduceColumns(ee.Reducer.toList(2), ["HYBAS_ID", "NEXT_DOWN"]).get("list")
    outlet_id, rows = ee.List([outlet_feature.get("HYBAS_ID"), table]).getInfo()
    ids = upstream_ids({int(a): int(b) for a, b in rows}, int(outlet_id))
    return basins.filter(ee.Filter.inList("HYBAS_ID", sorted(ids))).geometry().dissolve(100), ids


def bbox_geometry(aoi: dict, ee_module=None):
    ee = ee_module or __import__("ee")
    return ee.Geometry.Rectangle(list(aoi["bbox"]))


def describe(ids: Iterable[int]) -> str:
    ids = sorted(ids)
    return f"{len(ids)} HydroBASINS sub-basins"
