"""Rainfall-runoff equations for ungauged catchments (numpy only, no data access).

Rain -> runoff: SCS curve number, applied to every land/soil class separately, with the curve
number moved between dry (I), normal (II) and wet (III) by the rain of the previous five days.
Runoff -> flow: every sub-catchment has its own rain, wetness and Clark unit hydrograph. Its
time-area curve carries runoff to its outlet within the time of concentration, a linear reservoir
represents storage, and Muskingum routing takes the flow down the river to the catchment outlet.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

STEP_H = 0.25
# Clark storage R as a fraction of Tc. 0.3 gives the standard SCS unit peak (0.208 A / Tp) for a
# symmetric catchment; see test_clark_matches_scs_unit_peak.
STORAGE_RATIO = 0.3
MUSKINGUM_X = 0.25  # usual value for natural rivers
SEALED_CN = 98.0  # roofs, paving and water, TR-55 table 2-2a
DRY_MM, NORMAL_MM, WET_MM = 18.0, 44.5, 71.0  # centres of the SCS 5-day growing-season classes


# ---------------------------------------------------------------- antecedent soil moisture
def cn_dry(cn):
    return 4.2 * cn / (10 - 0.058 * cn)


def cn_wet(cn):
    return 23 * cn / (10 + 0.13 * cn)


def wetness(rain_5day_mm: float) -> float:
    """-1 (dry, condition I) .. 0 (normal, II) .. +1 (wet, III) from the previous 5 days' rain."""
    return float(np.interp(rain_5day_mm, [DRY_MM, NORMAL_MM, WET_MM], [-1.0, 0.0, 1.0]))


def cn_for(cn2, wet: float):
    """Curve number between conditions I, II and III, so the response has no sudden jumps.

    Roofs, paving and water have no soil to dry out, so they stay the same.
    """
    cn2 = np.asarray(cn2, dtype=float)
    edge = cn_dry(cn2) if wet < 0 else cn_wet(cn2)
    return np.where(cn2 >= SEALED_CN, cn2, cn2 + abs(wet) * (edge - cn2))


def runoff_mm(rain_mm, cn):
    """SCS direct runoff (mm) from cumulative rain, initial loss 0.2 S."""
    cn = np.asarray(cn, dtype=float)
    s = 25400.0 / cn - 254.0
    p = np.asarray(rain_mm, dtype=float)
    over = np.maximum(p - 0.2 * s, 0.0)
    return over**2 / (over + s + 1e-9)


# ---------------------------------------------------------------- time of concentration (hours)
def tc_giandotti(area_km2, length_km, mean_height_m):
    """mean_height_m: mean catchment elevation above the outlet."""
    return (4 * math.sqrt(area_km2) + 1.5 * length_km) / (0.8 * math.sqrt(max(mean_height_m, 0.5)))


def tc_kirpich(length_km, channel_slope):
    return 0.0663 * length_km**0.77 * channel_slope**-0.385


def tc_bransby_williams(area_km2, length_km, channel_slope):
    return 14.6 * length_km * area_km2**-0.1 * channel_slope**-0.2 / 60


def lag_nrcs(length_km, land_slope, cn):
    """NRCS lag (h): centre of the excess rain to the peak."""
    length_ft, slope_pct = length_km * 3280.84, 100 * land_slope
    return length_ft**0.8 * (1000 / cn - 9) ** 0.7 / (1900 * math.sqrt(slope_pct))


def tc_all(area_km2, length_km, channel_slope, land_slope, mean_height_m, cn, velocity_h) -> dict:
    return {
        "giandotti": tc_giandotti(area_km2, length_km, mean_height_m),
        "kirpich": tc_kirpich(length_km, channel_slope),
        "bransby_williams": tc_bransby_williams(area_km2, length_km, channel_slope),
        "nrcs_lag": lag_nrcs(length_km, land_slope, cn) / 0.6,
        "velocity": velocity_h,
    }


# ---------------------------------------------------------------- design rain
def growth_factor(idf: dict, years: float) -> float:
    """K(T) from a straight line through the published factors on Gumbel paper."""
    def y(t):
        return -math.log(-math.log(1 - 1 / t))

    ts = sorted(float(t) for t in idf["k"])
    ks = [idf["k"][int(t)] for t in ts]
    b, a = np.polyfit([y(t) for t in ts], ks, 1)
    return float(a + b * y(years))


def idf_depth(idf: dict, hours, years: float):
    return growth_factor(idf, years) * idf["a"] * np.asarray(hours, dtype=float) ** idf["n"]


def areal_reduction(area_km2: float, hours):
    """US Weather Bureau TP-29 areal reduction, the form used in the 2018 Deltares Msimbazi model."""
    e = np.exp(-1.1 * np.asarray(hours, dtype=float) ** 0.25)
    return 1 - e + e * np.exp(-0.00386 * area_km2)


def storm(idf: dict, area_km2: float, hours: float, years: float) -> np.ndarray:
    """Alternating-block storm (mm per STEP_H): every duration up to `hours` has its IDF depth."""
    t = np.arange(1, int(round(hours / STEP_H)) + 1) * STEP_H
    depth = idf_depth(idf, t, years) * areal_reduction(area_km2, t)
    blocks = np.sort(np.diff(np.concatenate([[0.0], depth])))[::-1]
    out = np.zeros_like(blocks)
    mid = (len(blocks) - 1) // 2
    for k, v in enumerate(blocks):
        out[mid + (k + 1) // 2 if k % 2 else mid - k // 2] = v
    return out


# ---------------------------------------------------------------- runoff -> flow
def route(flow: np.ndarray, hours: float) -> np.ndarray:
    """Muskingum routing down a river that takes `hours` to travel, in reaches of up to half an hour."""
    if hours < 0.17:  # shorter than one step can carry
        return flow
    n = math.ceil(hours / 0.5)
    k = hours / n
    d = k * (1 - MUSKINGUM_X) + STEP_H / 2
    a, b, c = (STEP_H / 2 - k * MUSKINGUM_X) / d, (STEP_H / 2 + k * MUSKINGUM_X) / d, 1 - STEP_H / d
    flow = flow.copy()
    for _ in range(n):
        before = out = 0.0
        for i, q in enumerate(flow):
            out = a * q + b * before + c * out
            before, flow[i] = q, out
    return flow


@lru_cache(maxsize=4096)
def _response(tc: float, route_h: float, zones: int) -> np.ndarray:
    """Outlet flow (mm per step) from 1 mm of runoff made in the first step in each travel-time zone."""
    n = math.ceil((6 * tc + route_h + 3 * math.sqrt(route_h)) / STEP_H)
    t, sub = np.arange(n + 1), 4
    c1 = STEP_H / (STORAGE_RATIO * tc + 0.5 * STEP_H)
    out = np.zeros((zones, n))
    for i in range(zones):
        # travel: runoff from zone i arrives spread over [i, i+1] * tc / zones
        delay = (i + (np.arange(sub) + 0.5) / sub) * tc / zones / STEP_H
        inflow = np.diff(np.clip(t[:, None] - delay, 0, 1).mean(axis=1))
        o = 0.0
        for k in range(n):
            new = c1 * inflow[k] + (1 - c1) * o
            out[i, k] = 0.5 * (o + new)
            o = new
        out[i] = route(out[i], route_h)
    return out


def hydrograph(c: dict, rain, wet, scale: float = 1.0) -> np.ndarray:
    """Storm flow (m3/s, without the flow between floods) at the catchment outlet every STEP_H.

    c["units"]: the sub-catchments, each with area_km2, tc_h, route_h (river travel time from its
    outlet to the catchment outlet), cn_values and zones, where zones[i][j] is the share of the
    sub-catchment in travel-time step i (0 = at its outlet) with curve number cn_values[j].
    rain: mm per step, one series for the whole catchment or one per sub-catchment.
    wet: wetness, one number or one per sub-catchment. scale: multiplies every travel time.
    """
    units = c["units"]
    rain = np.asarray(rain, dtype=float)
    rain = np.broadcast_to(rain, (len(units), rain.shape[-1]))
    parts = []
    for u, r, w in zip(units, rain, np.broadcast_to(wet, len(units)), strict=True):
        zones = np.asarray(u["zones"], dtype=float)
        cum = np.concatenate([[0.0], np.cumsum(r)])
        made = zones @ np.diff(runoff_mm(cum[:, None], cn_for(u["cn_values"], float(w))[None, :]), axis=0).T
        resp = _response(u["tc_h"] * scale, u["route_h"] * scale, len(zones))
        q = sum(np.convolve(m, h) for m, h in zip(made, resp, strict=True))
        parts.append(q * u["area_km2"] * 1e3 / (STEP_H * 3600))  # mm/step -> m3/s
    out = np.zeros(max(map(len, parts)))
    for q in parts:
        out[:len(q)] += q
    return out


def catchment_mean(c: dict, values) -> np.ndarray:
    """Area-weighted mean over the sub-catchments (first axis of values)."""
    return np.average(np.asarray(values, dtype=float), axis=0, weights=[u["area_km2"] for u in c["units"]])


def peak(c: dict, rain, wet, scale: float = 1.0) -> tuple[float, float]:
    """(peak flow m3/s with the flow between floods, hours from the start of the rain series to it)."""
    q = hydrograph(c, rain, wet, scale) + c.get("baseflow_m3s", 0.0)
    k = int(np.argmax(q))
    return float(q[k]), (k + 1) * STEP_H


def design_peak(c: dict, idf: dict, years: float, wet: float = 0.0, scale: float = 1.0) -> float:
    return peak(c, storm(idf, c["area_km2"], 24, years), wet, scale)[0]


def rain_threshold(c: dict, idf: dict, hours: float, flow: float, wet: float) -> float:
    """Rain depth (mm, catchment mean) in `hours` whose peak just reaches `flow`: flash flood guidance."""
    shape = storm(idf, c["area_km2"], hours, 10)
    shape = shape / shape.sum()
    lo, hi = 0.0, 1500.0
    for _ in range(22):  # to within 0.001 mm
        mid = 0.5 * (lo + hi)
        if peak(c, shape * mid, wet)[0] < flow:
            lo = mid
        else:
            hi = mid
    return hi
