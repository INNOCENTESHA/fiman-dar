"""One map of flood-prone areas: height above the nearest river, plus water that satellites keep seeing.

    python -m fiman.library.prone --library web/data/library --history web/data/flood_history/history.npz \
        --survey dar_es_salaam_historical_flood_extent.json

`library` holds the "what if" water levels (stage_1.0.geojson, ...) and the land that drains to the sea
without a river (no_river.geojson), where height above a river says nothing. `history` holds the count of
rainy seasons in which Sentinel-1 saw new water (`fiman.flood_mapping.history`). The survey is the household
survey of the Climate Risk Database (CC BY 4.0, see docs/flood-prone.md). It only checks the classes and does
not shape them; the page gets totals, never single homes.

Writes web/prone/prone.png (one colour per class) and prone.json (its corners, and the survey totals).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy import ndimage

from fiman import config

STAGES_M = (5.0, 3.0, 1.0)  # class 1, 2, 3: at most this far above the nearest river
RADAR = 4                   # class 4: water in RADAR_SEASONS or more rainy seasons, outside class 2 and 3
RADAR_SEASONS = 2
UNCHECKED = 5               # class 5: no river to measure from, so not checked (this is not "safe")
UNCHECKED_KM2 = 0.1         # smaller patches are left blank
EDGE_JUMP, EDGE_KM = 10, 1.2  # false water lines up along the edge of a radar picture
COLOURS = ("#ffffff", "#fbd38a", "#ee8a3a", "#b3243a", "#6a4bb0", "#8a939c")
FOLDER = config.CONFIG_DIR.parent / "web" / "prone"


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


def build(library: Path, history: Path, survey: Path | None, out: Path, cell_m: float = 40) -> dict:
    import rasterio
    from affine import Affine
    from pyproj import Transformer
    from rasterio import features, warp

    west, south, east, north = config.load_aoi("dar_es_salaam")["bbox"]
    to_map = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True).transform
    (x0, y0), (x1, y1) = to_map(west, south), to_map(east, north)
    w, h = round((x1 - x0) / cell_m), round((y1 - y0) / cell_m)
    grid = Affine((x1 - x0) / w, 0, x0, 0, -(y1 - y0) / h, y1)

    def raster(name: str) -> np.ndarray:
        geo = json.loads((library / name).read_text(encoding="utf-8"))
        shapes = [warp.transform_geom("EPSG:4326", "EPSG:3857", f["geometry"]) for f in geo["features"]]
        return features.rasterize(shapes, (h, w), transform=grid, dtype="uint8") > 0

    stages = [raster(f"stage_{stage:.1f}.geojson") for stage in STAGES_M]
    no_river = large(raster("no_river.geojson"), cell_m)
    with np.load(history) as z:
        a = Affine(*z["affine"])
        wet = (z["seasons_wet"] >= RADAR_SEASONS) & ~near_edge(z["seen"], abs(a.a))
        radar = np.zeros((h, w), dtype="uint8")
        warp.reproject(wet.astype("uint8"), radar, src_transform=a, src_crs=str(z["crs"]), dst_transform=grid,
                       dst_crs="EPSG:3857", resampling=warp.Resampling.max)
    height = combine(stages, np.zeros((h, w), dtype=bool))
    classes = combine(stages, radar > 0, no_river)

    out.mkdir(parents=True, exist_ok=True)
    shape = {"width": w, "height": h, "count": 1, "dtype": "uint8"}
    with rasterio.open(out / "prone.png", "w", driver="PNG", **shape) as png:
        png.write(classes, 1)
        png.write_colormap(1, {k: (*(int(c[i:i + 2], 16) for i in (1, 3, 5)), 255 if k else 0)
                               for k, c in enumerate(COLOURS)})
    info = {"bounds": [[south, west], [north, east]], "colours": COLOURS[1:], "stages_m": STAGES_M,
            "radar_seasons": RADAR_SEASONS}
    if survey:
        homes = json.loads(survey.read_text(encoding="utf-8"))["features"]
        info["survey"] = survey_totals(homes, height, grid)
    (out / "prone.json").write_text(json.dumps(info) + "\n", encoding="utf-8")
    return info


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.library.prone", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--library", type=Path, required=True)
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("--survey", type=Path)
    p.add_argument("--out-dir", type=Path, default=FOLDER)
    args = p.parse_args(argv)
    print(json.dumps(build(args.library, args.history, args.survey, args.out_dir)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
