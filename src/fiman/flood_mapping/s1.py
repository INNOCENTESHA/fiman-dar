"""Sentinel-1 SAR change detection for flood extent.

Method (all server-side in Earth Engine):
1. Select Sentinel-1 GRD IW scenes over the basin for an event window and a
   dry-season baseline, from the same relative orbit so the viewing geometry matches.
2. Speckle-filter, then take the event minimum and the baseline median (in dB).
3. Flood = (event - baseline) < diff_threshold AND event < max_event_db.
4. Remove permanent water (JRC GSW), steep slopes (Copernicus DEM) and high
   ground far from drainage (MERIT Hydro HAND), then drop tiny speckle clusters.
5. Summarise flooded area and exposed population (WorldPop).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fiman.config import DateWindow


@dataclass
class FloodResult:
    flood: Any            # ee.Image, 1 = flooded, masked elsewhere
    event_db: Any         # ee.Image
    baseline_db: Any      # ee.Image
    event_scenes: Any     # ee.ImageCollection
    relative_orbit: Any   # ee.Number


def _s1_collection(ee, region, window: DateWindow, cfg: dict):
    s1 = cfg["sentinel1"]
    pol = s1["polarisation"]
    return (
        ee.ImageCollection(s1["collection"])
        .filterBounds(region)
        .filterDate(*window.as_ee())
        .filter(ee.Filter.eq("instrumentMode", s1["instrument_mode"]))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", pol))
        .select(pol)
    )


def _despeckle(ee, radius_m: float):
    def fn(img):
        return img.focalMedian(radius_m, "circle", "meters").copyProperties(img, img.propertyNames())

    return fn


def static_masks(ee, cfg: dict):
    """Return an image that is 1 where flooding is physically plausible."""
    m = cfg["masks"]
    gsw = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence")
    not_permanent = gsw.unmask(0).lt(m["permanent_water_occurrence"])
    dem = ee.ImageCollection("COPERNICUS/DEM/GLO30").select("DEM").mosaic()
    dem = dem.setDefaultProjection("EPSG:4326", None, 30)
    flat = ee.Terrain.slope(dem).lt(m["max_slope_deg"])
    hand = ee.Image("MERIT/Hydro/v1_0_1").select("hnd")
    low = hand.lt(m["max_hand_m"])
    return not_permanent.And(flat).And(low)


def map_flood(ee, region, event: DateWindow, baseline: DateWindow, cfg: dict) -> FloodResult:
    det = cfg["detection"]
    radius = cfg["sentinel1"]["speckle_radius_m"]

    event_col = _s1_collection(ee, region, event, cfg)
    first = ee.Image(event_col.sort("system:time_start", False).first())
    orbit = first.get("relativeOrbitNumber_start")

    event_col = event_col.filter(ee.Filter.eq("relativeOrbitNumber_start", orbit))
    base_col = _s1_collection(ee, region, baseline, cfg).filter(
        ee.Filter.eq("relativeOrbitNumber_start", orbit)
    )

    event_db = event_col.map(_despeckle(ee, radius)).min().clip(region)
    baseline_db = base_col.map(_despeckle(ee, radius)).median().clip(region)

    diff = event_db.subtract(baseline_db)
    flood = diff.lt(det["diff_threshold_db"]).And(event_db.lt(det["max_event_db"]))
    flood = flood.And(static_masks(ee, cfg))
    connected = flood.selfMask().connectedPixelCount(det["min_connected_pixels"] + 1, True)
    flood = flood.updateMask(connected.gte(det["min_connected_pixels"])).selfMask().rename("flood")

    return FloodResult(flood, event_db, baseline_db, event_col, ee.Number(orbit))


def summarise(ee, result: FloodResult, region, cfg: dict) -> dict:
    """Compute flooded area and exposed population. Returns a small dict."""
    exp = cfg["exposure"]
    pop = (
        ee.ImageCollection(exp["population"])
        .filter(ee.Filter.eq("country", exp["population_country"]))
        .filter(ee.Filter.eq("year", exp["population_year"]))
        .first()
    )
    pop_scale = 100
    area = (
        result.flood.multiply(ee.Image.pixelArea())
        .reduceRegion(ee.Reducer.sum(), region, 10, maxPixels=1e10, tileScale=4)
        .get("flood")
    )
    pop = ee.Image(pop)
    # Share of each 100 m population cell that is flooded, times its population.
    flooded_share = (
        result.flood.unmask(0)
        .reduceResolution(ee.Reducer.mean(), maxPixels=1024)
        .reproject(pop.projection())
    )
    exposed = (
        pop.multiply(flooded_share)
        .reduceRegion(ee.Reducer.sum(), region, pop_scale, maxPixels=1e10, tileScale=4)
        .values()
        .get(0)
    )
    dates = result.event_scenes.aggregate_array("system:time_start").map(
        lambda t: ee.Date(t).format("YYYY-MM-dd'T'HH:mm:ss'Z'")
    )
    info = ee.Dictionary(
        {
            "flooded_area_m2": ee.Algorithms.If(area, area, 0),
            "exposed_population": ee.Algorithms.If(exposed, exposed, 0),
            "relative_orbit": result.relative_orbit,
            "event_scene_times": dates,
            "event_scene_count": result.event_scenes.size(),
        }
    ).getInfo()
    info["flooded_area_km2"] = round((info.pop("flooded_area_m2") or 0) / 1e6, 3)
    info["exposed_population"] = int(round(info["exposed_population"] or 0))
    return info


def hotspot_status(ee, result: FloodResult, hotspots: list[dict], buffer_m: int = 250) -> list[dict]:
    """Fraction of each hotspot's surroundings mapped as flooded."""
    fc = ee.FeatureCollection(
        [
            ee.Feature(ee.Geometry.Point([h["lon"], h["lat"]]).buffer(buffer_m), {"name": h["name"]})
            for h in hotspots
        ]
    )
    stats = result.flood.unmask(0).reduceRegions(fc, ee.Reducer.mean(), 10)
    rows = stats.reduceColumns(ee.Reducer.toList(2), ["name", "mean"]).get("list").getInfo()
    return [{"name": n, "flooded_fraction": round(v or 0, 3)} for n, v in rows]
