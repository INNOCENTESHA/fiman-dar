"""LISFLOOD-FP storm scenarios for Dar es Salaam ("rain on grid").

    python -m fiman.models.lisflood --bin /path/to/lisflood --out-dir web/data/model

For each 24-hour rainfall total in config/models.yaml the storm is rained onto every cell of
the Copernicus GLO-30 terrain, LISFLOOD-FP's inertial ("acceleration") solver moves the water,
and the maximum depth reached is turned into map polygons by depth class, with the number of
buildings (Overture Maps) and the depth at each known hotspot.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from fiman import config


# ---------------------------------------------------------------- pure helpers (tested)
def hyetograph(total_mm: float, hours: int, peak_hour: float, width_h: float) -> list[float]:
    """Hourly rain rates (mm/h) of a bell-shaped storm that sums to total_mm."""
    w = np.exp(-0.5 * ((np.arange(hours) + 0.5 - peak_hour) / width_h) ** 2)
    return [round(float(v), 4) for v in total_mm * w / w.sum()]


def rain_file(rates_mm_h: list[float], run_hours: int) -> str:
    """LISFLOOD-FP time series: rate (mm/h) at the start of each hour, zero afterwards."""
    rows = [(r, h) for h, r in enumerate(rates_mm_h) if h < run_hours]
    end = min(len(rates_mm_h), run_hours)
    rows += [(0.0, end)] + ([(0.0, run_hours)] if run_hours > end else [])
    return "# FIMAN design storm\n" + f"{len(rows)} hours\n" + "".join(f"{r:.4f} {h}\n" for r, h in rows)


def bci_file(xmin: float, ymin: float, xmax: float, ymax: float) -> str:
    """Free outflow on all four edges of the domain."""
    return (f"N {xmin} {xmax} FREE\nS {xmin} {xmax} FREE\n"
            f"W {ymin} {ymax} FREE\nE {ymin} {ymax} FREE\n")


def par_file(name: str, run_s: int, infiltration_m_s: float) -> str:
    return "\n".join([
        "DEMfile dem.asc", "manningfile n.asc", f"rainfall {name}.rain", "bcifile domain.bci",
        f"resroot {name}", "dirroot out", f"sim_time {run_s}", "initial_tstep 1",
        f"saveint {run_s}", "massint 3600", f"infiltration {infiltration_m_s:.3e}",
        "acceleration", "elevoff", "depthoff", ""])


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


# ---------------------------------------------------------------- cloud steps
def load_inputs(cfg: dict):
    from fiman.flood_mapping import pc
    from fiman.library.__main__ import load_dem

    lc = cfg["lisflood"]
    dem, affine = load_dem({"dem_collection": "cop-dem-glo-30", "crs": lc["crs"],
                            "resolution_m": lc["resolution_m"]}, lc["domain"])
    window = config.DateWindow(dt.date(2020, 1, 1), dt.date(2022, 12, 31))
    items = pc.search(pc.catalog(), "esa-worldcover", lc["domain"], window)
    wc = None
    if items:
        import odc.stac

        ds = odc.stac.load(pc.latest_set(items), bands=["map"], crs=lc["crs"], resolution=lc["resolution_m"],
                           bbox=lc["domain"], resampling="mode")
        wc = ds["map"].max("time").values  # tiles may land in separate time slices
        wc = wc[: dem.shape[0], : dem.shape[1]]
    return dem, affine, wc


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


def build_lisflood(cfg: dict, work: Path) -> Path:
    """Download and compile LISFLOOD-FP (CPU, OpenMP) into work/; return the binary."""
    import hashlib
    import zipfile

    import requests

    lc = cfg["lisflood"]
    zpath = work / "lisflood.zip"
    with requests.get(lc["source_url"], stream=True, timeout=600) as r:
        r.raise_for_status()
        with open(zpath, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    md5 = hashlib.md5(zpath.read_bytes()).hexdigest()
    if md5 != lc["source_md5"]:
        raise RuntimeError(f"LISFLOOD-FP download checksum {md5} != {lc['source_md5']}")
    zipfile.ZipFile(zpath).extractall(work / "src")
    src = next((work / "src").glob("LISFLOOD-FP*"))
    subprocess.run(["cmake", "-S", str(src), "-B", str(src / "build"), "-DCMAKE_BUILD_TYPE=Release"],
                   check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["cmake", "--build", str(src / "build"), "-j4", "--target", "lisflood"],
                   check=True, stdout=subprocess.DEVNULL)
    return src / "build" / "lisflood"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.models.lisflood", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bin", help="lisflood executable (built from source if omitted)")
    p.add_argument("--work", default="/tmp/fiman-lisflood")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--scenarios", help="comma-separated 24 h totals in mm (default: config)")
    p.add_argument("--verbose", action="store_true", help="print LISFLOOD-FP's own log")
    p.add_argument("--run-hours", type=float, help="override the simulated duration (for quick tests)")
    p.add_argument("--max-minutes", type=float, default=45.0,
                   help="stop a scenario that runs longer than this (wall clock)")
    p.add_argument("--merge", action="store_true",
                   help="only combine per-scenario results already in --out-dir into model.json")
    p.add_argument("--list-scenarios", action="store_true", help="print the configured scenarios as JSON")
    args = p.parse_args(argv)
    if args.list_scenarios:
        print(json.dumps(config.load_yaml(config.CONFIG_DIR / "models.yaml")["lisflood"]["scenarios_mm"]))
        return 0
    if args.merge:
        summary = merge(Path(args.out_dir))
        print(json.dumps(summary, indent=2))
        return 0

    cfg = config.load_yaml(config.CONFIG_DIR / "models.yaml")
    lc = cfg["lisflood"]
    if args.run_hours:
        lc["run_hours"] = args.run_hours
    aoi = config.load_aoi("dar_es_salaam")
    work, out = Path(args.work), Path(args.out_dir)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    binary = Path(args.bin) if args.bin else build_lisflood(cfg, work)

    print(f"[{time.strftime('%H:%M:%S')}] loading terrain and land cover", file=sys.stderr, flush=True)
    dem, affine, wc = load_inputs(cfg)
    res = float(lc["resolution_m"])
    sea = ~np.isfinite(dem) | (dem <= lc["sea_level_m"])
    dem = np.where(np.isfinite(dem), dem, 0.0).astype("float32")
    rows, cols = dem.shape
    xll, yll = affine.c, affine.f - rows * res
    n = manning_grid(wc, lc["manning"]) if wc is not None else np.full(dem.shape, lc["manning"]["default"])
    run_dir = work / "run"
    (run_dir / "out").mkdir(parents=True, exist_ok=True)
    write_asc(run_dir / "dem.asc", dem, xll, yll, res)
    write_asc(run_dir / "n.asc", n.astype("float32"), xll, yll, res)
    (run_dir / "domain.bci").write_text(bci_file(xll, yll, xll + cols * res, yll + rows * res))
    print(f"domain {cols} x {rows} cells at {res:.0f} m; worldcover {'yes' if wc is not None else 'no'}",
          file=sys.stderr)

    from pyproj import Transformer

    to_grid = Transformer.from_crs("EPSG:4326", lc["crs"], always_xy=True).transform
    inv = ~affine
    try:
        from fiman.library import overture

        w, s, e, n_ = lc["domain"]
        b_lon, b_lat = overture.buildings([w, s, e, n_], overture.latest_release())
        bx, by = to_grid(b_lon, b_lat)
        bc, br = inv * (np.asarray(bx), np.asarray(by))
        b_rc = (np.floor(br).astype(int), np.floor(bc).astype(int))
        ok = (b_rc[0] >= 0) & (b_rc[0] < rows) & (b_rc[1] >= 0) & (b_rc[1] < cols)
        b_rc = (b_rc[0][ok], b_rc[1][ok])
    except Exception as exc:  # noqa: BLE001 - depths still publish without building counts
        print(f"buildings skipped: {exc}", file=sys.stderr)
        b_rc = None

    print(f"[{time.strftime('%H:%M:%S')}] buildings ready", file=sys.stderr, flush=True)
    hotspots = []
    for h in aoi.get("hotspots", []):
        hc, hr = inv * to_grid(h["lon"], h["lat"])
        if 0 <= hr < rows and 0 <= hc < cols:
            hotspots.append((h["name"], int(hr), int(hc)))
    radius = max(1, int(round(250 / res)))

    classes = [float(c) for c in lc["depth_classes_m"]]
    totals = [float(x) for x in args.scenarios.split(",")] if args.scenarios else lc["scenarios_mm"]
    results = []
    for total in totals:
        name = f"rain_{int(total)}mm"
        rates = hyetograph(total, lc["storm_hours"], lc["peak_hour"], lc["peak_width_h"])
        (run_dir / f"{name}.rain").write_text(rain_file(rates, lc["run_hours"]))
        (run_dir / f"{name}.par").write_text(par_file(name, int(float(lc["run_hours"]) * 3600),
                                                       lc["infiltration_mm_h"] / 1000 / 3600))
        t0 = time.time()
        cmd = [str(binary.resolve())] + (["-v"] if args.verbose else []) + [f"{name}.par"]
        print(f"[{time.strftime('%H:%M:%S')}] running {name}", file=sys.stderr, flush=True)
        try:
            proc = subprocess.run(cmd, cwd=run_dir, capture_output=True, text=True,
                                  timeout=args.max_minutes * 60)
        except subprocess.TimeoutExpired as exc:
            tail = exc.stdout or ""
            tail = tail.decode(errors="replace") if isinstance(tail, bytes) else tail
            print(f"{name} stopped after {args.max_minutes} min; LISFLOOD-FP log tail:\n{tail[-3000:]}",
                  file=sys.stderr, flush=True)
            continue
        took = round(time.time() - t0)
        mass = run_dir / "out" / f"{name}.mass"
        if mass.exists():
            print("mass balance (last lines):\n" + "".join(mass.read_text().splitlines(True)[-3:]),
                  file=sys.stderr)
        if proc.returncode != 0 or args.verbose:
            print(proc.stdout[-4000:], proc.stderr[-2000:], file=sys.stderr)
        if proc.returncode != 0:
            raise RuntimeError(f"LISFLOOD-FP failed for {name}")
        depth = read_asc(run_dir / "out" / f"{name}.max")
        depth[sea] = np.nan
        cls = classify(depth, classes)
        first = classes.index(float(lc.get("map_min_depth_m", classes[0]))) + 1
        fc = depth_polygons(np.where(cls >= first, cls, 0).astype("uint8"), affine, lc["crs"], classes, res)
        (out / f"{name}.geojson").write_text(json.dumps(fc), encoding="utf-8")
        area = {f">={c}m": round(float((cls >= i).sum()) * res * res / 1e6, 2)
                for i, c in enumerate(classes, start=1)}
        blds = None
        if b_rc is not None:
            bd = np.nan_to_num(depth[b_rc], nan=0.0)
            blds = {f">={c}m": int((bd >= c).sum()) for c in classes}
        spots = []
        for hname, hr, hc in hotspots:
            win = depth[max(0, hr - radius): hr + radius + 1, max(0, hc - radius): hc + radius + 1]
            spots.append({"name": hname, "max_depth_m": round(float(np.nanmax(win)), 2)
                          if np.isfinite(win).any() else None})
        results.append({"name": name, "rain_24h_mm": total, "file": f"{name}.geojson",
                        "flooded_km2": area, "buildings": blds, "hotspots": spots, "runtime_s": took})
        (out / f"{name}.json").write_text(json.dumps(results[-1], indent=2), encoding="utf-8")
        print(f"{name}: {took}s, flooded {area}, buildings {blds}", file=sys.stderr)

    summary = make_summary(lc, results)
    (out / "model.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    json.dump(summary, sys.stdout, indent=2)
    print()
    return 0


def merge(out: Path) -> dict:
    """Combine per-scenario results (from parallel jobs) into model.json."""
    lc = config.load_yaml(config.CONFIG_DIR / "models.yaml")["lisflood"]
    results = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("rain_*mm.json")]
    results.sort(key=lambda r: r["rain_24h_mm"])
    summary = make_summary(lc, results)
    (out / "model.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def make_summary(lc: dict, results: list[dict]) -> dict:
    res = float(lc["resolution_m"])
    classes = [float(c) for c in lc["depth_classes_m"]]
    return {
        "model": "LISFLOOD-FP 8.2 (acceleration solver), rain on grid",
        "terrain": f"Copernicus GLO-30 at {res:.0f} m; friction from ESA WorldCover",
        "domain": lc["domain"], "depth_classes_m": classes,
        "assumptions": {"storm": f"{lc['storm_hours']} h bell-shaped, peak at hour {lc['peak_hour']}",
                        "infiltration_mm_h": lc["infiltration_mm_h"], "drains": "not modelled",
                        "sea": "free outflow at the domain edge"},
        "scenarios": results,
        "caveat": "Terrain is a 30 m surface model resampled: buildings and trees are partly in it, "
                  "and drains and culverts are missing. Treat depths as indicative.",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


if __name__ == "__main__":
    raise SystemExit(main())
