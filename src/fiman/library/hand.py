"""Height Above Nearest Drainage (HAND) using pyflwdir (D8 routing).

Either for one basin draining to an outlet, or for every river in a region (outlet=None).
"""

from __future__ import annotations

import numpy as np

from fiman.library.streams import burn


def compute(dem: np.ndarray, affine, outlet_xy: tuple[float, float] | None, resolution_m: float | None,
            outlet_snap_min_area_km2: float, stream_min_area_km2: float,
            mapped: np.ndarray | None = None, burn_m: float = 0.0,
            mapped_min_area_km2: float = 0.5) -> dict:
    """Return HAND (NaN outside the area), the area mask, stream mask and drained area (km2).

    dem is on a metric grid, or on a lon/lat one when resolution_m is None. With an outlet, the area is
    the basin upstream of it; without, all land in the grid. With a mask of mapped streams, these are
    burned in to steer the flow, and count as channels from a smaller drained area on. Heights are always
    measured on the original terrain.
    """
    import pyflwdir

    nodata = -9999.0
    land = np.isfinite(dem) & (np.nan_to_num(dem) > 0)  # without the sea and no-data: rivers end at the coast
    z = np.where(land, dem, nodata).astype("float32")
    if mapped is None:
        mapped = np.zeros(z.shape, dtype=bool)
    flw = pyflwdir.from_dem(burn(z, mapped & land, burn_m), nodata=nodata, transform=affine,
                            latlon=resolution_m is None, outlets="edge")
    if resolution_m is None:
        area = np.where(land, flw.upstream_area("km2"), 0)
    else:
        area = np.where(land, flw.accuflux(land.astype("float32")), 0) * resolution_m**2 / 1e6

    if outlet_xy is None:
        x = y = float("nan")
        basin = land
    else:
        rows, cols = np.nonzero(area > outlet_snap_min_area_km2)
        xs, ys = affine.c + (cols + 0.5) * affine.a, affine.f + (rows + 0.5) * affine.e
        i = int(np.argmin(np.hypot(xs - outlet_xy[0], ys - outlet_xy[1])))
        x, y = xs[i], ys[i]
        basin = flw.basins(idxs=np.array([rows[i] * z.shape[1] + cols[i]])) > 0

    streams = ((area > stream_min_area_km2) | (mapped & (area > mapped_min_area_km2))) & basin
    # Hollows fill with water before it moves on (Jangwani is one). Then evened out along the flow, so
    # that a bridge or roof in the channel is not taken for the river bed.
    level = flw.dem_adjust(pyflwdir.dem.fill_depressions(z, nodata=nodata, outlets="edge")[0])
    drains = flw.accuflux(streams.astype("float32"), direction="down") > 0
    hand = np.where(basin & drains, np.maximum(flw.hand(streams, level), 0), np.nan).astype("float32")
    return {"hand": hand, "basin": basin, "streams": streams, "area_km2": area, "flw": flw,
            "outlet_xy": (float(x), float(y))}
