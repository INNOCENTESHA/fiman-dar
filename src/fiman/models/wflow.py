"""Wflow (Deltares, open source) river-flow model for the Ruvu and the Dar es Salaam rivers.

    python -m fiman.models.wflow build --dir /tmp/wflow          # static maps + settings
    python -m fiman.models.wflow forcing --dir /tmp/wflow        # rain, evaporation, temperature
    julia -e 'using Wflow; Wflow.run("/tmp/wflow/wflow_sbm.toml")'
    python -m fiman.models.wflow report --dir /tmp/wflow --out web/data/wflow.json

The model is built from open data only: river network from the Copernicus GLO-90 terrain
(pyflwdir, upscaled to about 1 km), land cover from ESA WorldCover (Manning's n), and daily
weather from ERA5 plus the GFS/ECMWF/ICON forecast (Open-Meteo). Soil and vegetation use
Wflow's defaults until soil maps are added.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np

from fiman import config

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DAILY = "precipitation_sum,et0_fao_evapotranspiration,temperature_2m_mean"


# ---------------------------------------------------------------- pure helpers (tested)
def river_width(uparea_km2: np.ndarray) -> np.ndarray:
    """Bankfull width (m) from upstream area, a common hydraulic-geometry power law."""
    return np.clip(1.22 * np.maximum(uparea_km2, 0.0) ** 0.557, 2.0, 400.0)


# PCRaster ldd codes -> (row, col) step on a north-up grid; 5 is a pit
_LDD_STEP = {1: (1, -1), 2: (1, 0), 3: (1, 1), 4: (0, -1), 6: (0, 1), 7: (-1, -1), 8: (-1, 0), 9: (-1, 1)}


def clean_ldd(ldd: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """Mask ldd to `keep`; cells that drain out of it become pits. Raise if any loop remains."""
    out = np.where(keep, ldd, 255).astype("uint8")
    ny, nx = out.shape
    down = np.full(out.shape, -1, dtype="int64")
    for code, (dr, dc) in _LDD_STEP.items():
        rr, cc = np.nonzero(out == code)
        r2, c2 = rr + dr, cc + dc
        inside = (r2 >= 0) & (r2 < ny) & (c2 >= 0) & (c2 < nx)
        ok = inside.copy()
        ok[inside] = out[r2[inside], c2[inside]] != 255
        out[rr[~ok], cc[~ok]] = 5
        down[rr[ok], cc[ok]] = r2[ok] * nx + c2[ok]
    # every active cell must reach a pit: follow links, at most n steps
    flat = down.ravel()
    cur = np.flatnonzero(flat >= 0)
    for _ in range(out.size):
        if cur.size == 0:
            break
        cur = flat[cur]
        cur = cur[flat[cur] >= 0]
    if cur.size:
        raise ValueError(f"drainage map has loops ({cur.size} cells)")
    return out


def slope_mm(dem: np.ndarray, transform) -> np.ndarray:
    """Terrain slope (m/m) of a lat/lon grid, with cell sizes converted to metres."""
    rows = transform.f + (np.arange(dem.shape[0]) + 0.5) * transform.e
    dy = abs(transform.e) * 111_320.0
    dx = abs(transform.a) * 111_320.0 * np.cos(np.radians(rows))[:, None]
    z = np.where(np.isfinite(dem), dem, np.nanmean(dem) if np.isfinite(dem).any() else 0.0)
    gy, gx = np.gradient(z)
    return np.hypot(gx / dx, gy / dy).astype("float32")


def weather_grid(bbox, step: float) -> list[tuple[float, float]]:
    """(lat, lon) points every `step` degrees covering bbox, for the weather requests."""
    w, s, e, n = bbox
    lats = np.arange(s + step / 2, n, step)
    lons = np.arange(w + step / 2, e, step)
    return [(round(float(la), 4), round(float(lo), 4)) for la in lats for lo in lons]


def nearest_index(points: list[tuple[float, float]], lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Index of the nearest weather point for every model cell (lat/lon 2-D arrays)."""
    pl = np.array([p[0] for p in points])
    po = np.array([p[1] for p in points])
    d = (lat[..., None] - pl) ** 2 + (lon[..., None] - po) ** 2
    return np.argmin(d, axis=-1)


# Uniform soil and vegetation values (first version; to be replaced by SoilGrids-based maps).
# Units follow Wflow v1: mm, mm/day, 1/mm.
SOIL_UNIFORM = {
    "soil__thickness": 2000.0,
    "soil_surface_water__vertical_saturated_hydraulic_conductivity": 250.0,
    "soil_water__vertical_saturated_hydraulic_conductivity_scale_parameter": 0.001,
    "soil_water__residual_volume_fraction": 0.08,
    "soil_water__saturated_volume_fraction": 0.45,
    "subsurface_water__horizontal_to_vertical_saturated_hydraulic_conductivity_ratio": 100.0,
    "vegetation_root__depth": 600.0,
    "vegetation_canopy__gap_fraction": 0.6,
}
N_LAYERS = 4  # soil_layer__thickness [100, 300, 800] plus the rest of the column


def snap_gauges(ys: np.ndarray, xs: np.ndarray, river: np.ndarray, uparea: np.ndarray,
                gauges: list[dict], radii: tuple[int, ...] = (2, 4, 8)) -> list[dict]:
    """Move each gauge to the model river cell with the largest upstream area near it.

    A gauge on a big river can set `model_min_km2` so a nearby tributary is not taken instead.
    """
    out = []
    for g in gauges:
        r0 = int(np.abs(ys - g["lat"]).argmin())
        c0 = int(np.abs(xs - g["lon"]).argmin())
        pick = None
        for rad in radii:
            r1, r2 = max(r0 - rad, 0), min(r0 + rad + 1, len(ys))
            c1, c2 = max(c0 - rad, 0), min(c0 + rad + 1, len(xs))
            win = np.where(river[r1:r2, c1:c2] > 0, np.nan_to_num(uparea[r1:r2, c1:c2], nan=-1.0), -1.0)
            if win.max() > max(float(g.get("model_min_km2", 0)), 0):
                rr, cc = np.unravel_index(int(win.argmax()), win.shape)
                pick = (r1 + rr, c1 + cc)
                break
        if pick is None:
            print(f"gauge {g['id']}: no model river nearby, left out", file=sys.stderr)
            continue
        out.append({**g, "model_lat": round(float(ys[pick[0]]), 5), "model_lon": round(float(xs[pick[1]]), 5),
                    "model_uparea_km2": round(float(uparea[pick]), 1)})
    return out


def toml_text(cfg: dict, start: str, end: str, gauges: list[dict]) -> str:
    """Wflow v1 settings: daily sbm with kinematic wave, Q written at each gauge."""
    cols = "".join(
        f'\n[[output.csv.column]]\nheader = "{g["id"]}"\ncoordinate.x = {g.get("model_lon", g["lon"])}\n'
        f'coordinate.y = {g.get("model_lat", g["lat"])}\nparameter = "river_water__volume_flow_rate"\n'
        for g in gauges)
    uniform = "".join(f"\n[input.static.{k}]\nvalue = {v}\n" for k, v in SOIL_UNIFORM.items())
    return f'''dir_input = "."
dir_output = "output"

[time]
starttime = {start}T00:00:00
endtime = {end}T00:00:00
timestepsecs = 86400

[logging]
loglevel = "info"

[input]
path_forcing = "forcing.nc"
path_static = "staticmaps.nc"
basin__local_drain_direction = "wflow_ldd"
river_location__mask = "wflow_river"
subbasin_location__count = "wflow_subcatch"

[input.forcing]
atmosphere_water__precipitation_volume_flux = "precip"
land_surface_water__potential_evaporation_volume_flux = "pet"
atmosphere_air__temperature = "temp"

[input.static]
river__length = "wflow_riverlength"
river__width = "wflow_riverwidth"
river__slope = "RiverSlope"
river_water_flow__manning_n_parameter = "N_River"
land_surface_water_flow__manning_n_parameter = "N"
land_surface__slope = "Slope"
compacted_soil__area_fraction = "PathFrac"
soil_layer_water__brooks_corey_exponent = "c"
{uniform}
[model]
type = "sbm"
cold_start__flag = true
snow__flag = false
kinematic_wave__adaptive_time_step_flag = true
soil_layer__thickness = [100, 300, 800]

[output.csv]
path = "q_gauges.csv"
{cols}'''


# ---------------------------------------------------------------- cloud steps
def build(cfg: dict, out: Path) -> None:
    """Static maps from GLO-90 terrain (pyflwdir) and WorldCover, written to staticmaps.nc."""
    import odc.stac
    import pyflwdir
    import xarray as xr

    from fiman.flood_mapping import pc

    wc = cfg["wflow"]
    bbox, fine, factor = wc["bbox"], wc["fine_res_deg"], int(wc["upscale_factor"])
    window = config.DateWindow(dt.date(1980, 1, 1), dt.date(2030, 1, 1))
    cat = pc.catalog()
    items = pc.search(cat, "cop-dem-glo-90", bbox, window)
    ds = odc.stac.load(items, bands=["data"], crs="EPSG:4326", resolution=fine, bbox=bbox,
                       resampling="bilinear")
    dem = ds["data"].max("time").values.astype("float32")
    gb = ds.odc.geobox
    dem[~np.isfinite(dem) | (dem <= 0)] = -9999.0  # sea and gaps: rivers end at the coast
    # trim so the grid divides exactly into model cells
    ny, nx = (dem.shape[0] // factor) * factor, (dem.shape[1] // factor) * factor
    dem = dem[:ny, :nx]
    transform = gb.affine
    flw = pyflwdir.from_dem(dem, nodata=-9999.0, transform=transform, latlon=True, outlets="edge")
    upa = flw.upstream_area(unit="km2")
    flw_up, idxs_out = flw.upscale(scale_factor=factor, uparea=upa, method="ihu")
    upa_out = np.where(idxs_out >= 0, upa.flat[np.maximum(idxs_out, 0)], 0.0)
    river = upa_out >= float(wc["river_min_area_km2"])
    riv_fine = upa >= float(wc["river_min_area_km2"])
    rivlen = flw.subgrid_rivlen(idxs_out, mask=riv_fine, direction="up", unit="m")
    rivslp = flw.subgrid_rivslp(idxs_out, elevtn=dem, length=1000, mask=riv_fine)
    dem_up = dem.reshape(ny // factor, factor, nx // factor, factor)
    dem_up = np.where(dem_up == -9999.0, np.nan, dem_up)
    with np.errstate(all="ignore"):
        dem_up = np.nanmean(dem_up, axis=(1, 3)).astype("float32")
        slope = slope_mm(dem_up, flw_up.transform)
    land = np.isfinite(dem_up) & (dem_up > 0) & np.asarray(flw_up.mask).reshape(flw_up.shape)
    ldd = flw_up.to_array("ldd").astype("uint8")
    subcatch = flw_up.basins().astype("int32")

    # Manning's n for overland flow from WorldCover (mode per model cell)
    t2 = flw_up.transform
    up_res = abs(t2.a)
    wc_window = config.DateWindow(dt.date(2020, 1, 1), dt.date(2022, 12, 31))
    wc_items = pc.search(cat, "esa-worldcover", bbox, wc_window)
    n_land = np.full(ldd.shape, 0.072, dtype="float32")
    path_frac = np.full(ldd.shape, 0.01, dtype="float32")
    if wc_items:
        lc = odc.stac.load(pc.latest_set(wc_items), bands=["map"], crs="EPSG:4326", resolution=up_res,
                           bbox=bbox, resampling="mode")["map"].max("time").values
        lc = lc[: ldd.shape[0], : ldd.shape[1]]
        table = cfg["lisflood"]["manning"]
        for cls, val in table["classes"].items():
            n_land[lc[: n_land.shape[0], : n_land.shape[1]] == int(cls)] = float(val)
        path_frac[lc[: path_frac.shape[0], : path_frac.shape[1]] == 50] = 0.6  # built-up: sealed ground

    ys = t2.f + (np.arange(ldd.shape[0]) + 0.5) * t2.e
    xs = t2.c + (np.arange(ldd.shape[1]) + 0.5) * t2.a
    keep = land & (ldd != 255)
    nan = np.float32(np.nan)

    def f32(a, fill=nan):
        return (["y", "x"], np.where(keep, a, fill).astype("float32"))

    sm = xr.Dataset(
        {
            "wflow_ldd": (["y", "x"], clean_ldd(ldd, keep)),
            "wflow_river": (["y", "x"], np.where(keep & river, 1, 0).astype("uint8")),
            "wflow_subcatch": (["y", "x"], np.where(keep, subcatch, 0).astype("int32")),
            "wflow_dem": f32(dem_up),
            "Slope": f32(np.maximum(slope, 1e-4)),
            "wflow_riverlength": f32(np.maximum(rivlen, up_res * 111000 * 0.5)),
            "wflow_riverwidth": f32(river_width(upa_out)),
            "RiverSlope": f32(np.maximum(rivslp, 1e-4)),
            "N_River": f32(np.full(ldd.shape, 0.036)),
            "N": f32(n_land),
            "uparea": f32(upa_out),
            "PathFrac": f32(path_frac),
            "c": (["layer", "y", "x"], np.repeat(f32(np.full(ldd.shape, 10.0))[1][None], N_LAYERS, 0)),
        },
        coords={"y": ys, "x": xs, "layer": np.arange(1, N_LAYERS + 1)},
    )
    sm["wflow_ldd"].attrs["_FillValue"] = 255
    for v in ("wflow_subcatch", "wflow_river"):
        sm[v].attrs["_FillValue"] = 0
    sm.rio.write_crs("EPSG:4326", inplace=True) if hasattr(sm, "rio") else None
    out.mkdir(parents=True, exist_ok=True)
    sm.to_netcdf(out / "staticmaps.nc")
    print(f"wflow grid {ldd.shape[1]} x {ldd.shape[0]} at {up_res:.4f} deg; land cells {int(keep.sum())}; "
          f"river cells {int((keep & river).sum())}; largest basin {float(upa_out.max()):.0f} km2",
          file=sys.stderr)


def _get(url: str, params: dict, tries: int = 5) -> list[dict]:
    import requests

    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, timeout=300)
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else [data]
        except requests.RequestException as exc:
            if attempt == tries - 1:
                raise
            print(f"weather retry {attempt + 1}: {exc}", file=sys.stderr)
            time.sleep(40 * (attempt + 1))
    raise AssertionError("unreachable")


def forcing(cfg: dict, out: Path, start: dt.date, forecast_days: int) -> tuple[str, str]:
    """Daily precip / PET / temperature on the model grid; ERA5 history then forecast."""
    import xarray as xr

    wc = cfg["wflow"]
    pts = weather_grid(wc["bbox"], float(wc["weather_step_deg"]))
    base = {"latitude": ",".join(str(p[0]) for p in pts), "longitude": ",".join(str(p[1]) for p in pts),
            "daily": DAILY, "timezone": "Africa/Dar_es_Salaam"}
    today = dt.date.today()
    hist_end = today - dt.timedelta(days=6)  # ERA5 lags about five days
    series = [dict() for _ in pts]
    chunk = dt.timedelta(days=365 * 3)
    s = start
    while s <= hist_end:
        e = min(s + chunk, hist_end)
        for i, res in enumerate(_get(ARCHIVE_URL, {**base, "start_date": str(s), "end_date": str(e)})):
            d = res["daily"]
            for k, day in enumerate(d["time"]):
                series[i][day] = (d["precipitation_sum"][k], d["et0_fao_evapotranspiration"][k],
                                  d["temperature_2m_mean"][k])
        s = e + dt.timedelta(days=1)
        time.sleep(5)
    try:
        fc = _get(FORECAST_URL, {**base, "past_days": 7, "forecast_days": forecast_days})
    except Exception as exc:  # noqa: BLE001 - history alone still gives current river flow
        print(f"forecast unavailable, running on history only: {exc}", file=sys.stderr)
        fc = []
    for i, res in enumerate(fc):
        d = res["daily"]
        for k, day in enumerate(d["time"]):
            if day not in series[i] or day > str(hist_end):
                series[i][day] = (d["precipitation_sum"][k], d["et0_fao_evapotranspiration"][k],
                                  d["temperature_2m_mean"][k])
    days = sorted(set().union(*[set(x) for x in series]))
    arr = np.full((len(days), len(pts), 3), np.nan, dtype="float32")
    for i, ser in enumerate(series):
        for k, day in enumerate(days):
            if day in ser:
                arr[k, i] = [np.nan if v is None else v for v in ser[day]]
    # fill gaps with the mean of the other points that day, then zeros
    with np.errstate(all="ignore"):
        day_mean = np.nanmean(arr, axis=1, keepdims=True)
    arr = np.where(np.isfinite(arr), arr, day_mean)
    arr = np.nan_to_num(arr, nan=0.0)

    sm = xr.open_dataset(out / "staticmaps.nc")
    lat2, lon2 = np.meshgrid(sm["y"].values, sm["x"].values, indexing="ij")
    idx = nearest_index(pts, lat2, lon2)
    # right-labelled: the total for day D is stamped D + 1 at 00:00
    times = [np.datetime64(dt.date.fromisoformat(d) + dt.timedelta(days=1)) for d in days]
    data = {name: (["time", "y", "x"], arr[:, idx, j]) for j, name in enumerate(("precip", "pet", "temp"))}
    fds = xr.Dataset(data, coords={"time": times, "y": sm["y"].values, "x": sm["x"].values})
    chunks = (1, fds.sizes["y"], fds.sizes["x"])
    enc = {v: {"chunksizes": chunks, "zlib": True} for v in ("precip", "pet", "temp")}
    fds.to_netcdf(out / "forcing.nc", encoding=enc)
    sm.close()
    first, last = str(times[0])[:10], str(times[-1])[:10]
    print(f"forcing {len(days)} days from {first} to {last}; {len(pts)} weather points", file=sys.stderr)
    return first, last


def report(cfg: dict, run_dir: Path, out_file: Path) -> dict:
    """Simulated discharge at each gauge: recent days, forecast peak, and simple ratings."""
    import csv

    from fiman.gauges import level, thresholds

    rows = list(csv.DictReader(open(run_dir / "output" / "q_gauges.csv", encoding="utf-8")))
    today = dt.date.today().isoformat()
    gauges = [g for g in config.load_aoi("dar_es_salaam")["gauges"]]
    out = []
    for g in gauges:
        dates = [r["time"][:10] for r in rows]
        q = [float(r[g["id"]]) if r.get(g["id"]) not in (None, "", "NaN") else None for r in rows]
        th = thresholds(dates, q) if len([v for v in q if v is not None]) > 400 else {}
        recent = [(d, v) for d, v in zip(dates, q, strict=True) if d <= today][-30:]
        future = [(d, v) for d, v in zip(dates, q, strict=True) if d > today and v is not None]
        peak_day, peak = max(future, key=lambda dv: dv[1]) if future else (None, None)
        now = recent[-1][1] if recent else None
        out.append({"id": g["id"], "name": g["name"], "lat": g["lat"], "lon": g["lon"],
                    "discharge": None if now is None else round(now, 2),
                    "level": level(now, th) if th else None,
                    "forecast_peak": None if peak is None else round(peak, 2), "forecast_peak_day": peak_day,
                    "forecast_level": level(peak, th) if th and peak is not None else None,
                    "thresholds": th,
                    "series": [{"day": d, "q": None if v is None else round(v, 2)}
                               for d, v in recent + future]})
    result = {"model": "Wflow sbm (kinematic wave), daily, built from open data",
              "units": "m3/s", "gauges": out,
              "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.models.wflow", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=["build", "forcing", "report"])
    p.add_argument("--dir", required=True)
    p.add_argument("--out", help="report: output json")
    p.add_argument("--years", type=float, help="forcing: years of history (default config)")
    args = p.parse_args(argv)
    cfg = config.load_yaml(config.CONFIG_DIR / "models.yaml")
    d = Path(args.dir)
    if args.step == "build":
        build(cfg, d)
    elif args.step == "forcing":
        years = args.years or float(cfg["wflow"]["history_years"])
        start = dt.date.today() - dt.timedelta(days=int(365.25 * years))
        first, last = forcing(cfg, d, start, int(cfg["wflow"]["forecast_days"]))
        import xarray as xr

        with xr.open_dataset(d / "staticmaps.nc") as sm:
            gauges = snap_gauges(sm["y"].values, sm["x"].values, sm["wflow_river"].values,
                                 sm["uparea"].values, config.load_aoi("dar_es_salaam")["gauges"])
        for g in gauges:
            print(f"gauge {g['id']} -> {g['model_lat']}, {g['model_lon']} ({g['model_uparea_km2']} km2)",
                  file=sys.stderr)
        state_time = (dt.date.fromisoformat(first) - dt.timedelta(days=1)).isoformat()
        (d / "wflow_sbm.toml").write_text(toml_text(cfg, state_time, last, gauges), encoding="utf-8")
    else:
        res = report(cfg, d, Path(args.out))
        for g in res["gauges"]:
            print(g["name"], g["discharge"], g["level"], g["forecast_peak"], g["forecast_peak_day"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
