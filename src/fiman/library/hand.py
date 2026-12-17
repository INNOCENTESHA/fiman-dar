"""Height Above Nearest Drainage (HAND) using pysheds (D8 routing).

Either for one basin draining to an outlet, or for every river in a region (outlet=None).
"""

from __future__ import annotations

import numpy as np

if not hasattr(np, "in1d"):  # pysheds 0.5 still calls np.in1d, removed in NumPy 2.4
    np.in1d = np.isin


def compute(dem: np.ndarray, affine, crs: str, outlet_xy: tuple[float, float] | None,
            resolution_m: float, outlet_snap_min_area_km2: float, stream_min_area_km2: float) -> dict:
    """Return HAND (NaN outside the area), the area mask, stream mask and accumulation.

    With an outlet, the area is the basin upstream of it; without, all land in the grid.
    """
    import pyproj
    from pysheds.grid import Grid
    from pysheds.sview import Raster, ViewFinder

    nodata = -9999.0
    arr = np.where(np.isfinite(dem), dem, nodata).astype("float64")
    vf = ViewFinder(affine=affine, shape=arr.shape, nodata=nodata, crs=pyproj.Proj(crs))
    grid = Grid(viewfinder=vf)
    raster = Raster(arr, viewfinder=vf)

    conditioned = grid.resolve_flats(grid.fill_depressions(grid.fill_pits(raster)))
    fdir = grid.flowdir(conditioned)
    acc = grid.accumulation(fdir)
    cell_km2 = resolution_m * resolution_m / 1e6

    if outlet_xy is None:
        x = y = float("nan")
        basin = np.ones(arr.shape, dtype=bool)
    else:
        snap_mask = acc > outlet_snap_min_area_km2 / cell_km2
        x, y = grid.snap_to_mask(snap_mask, outlet_xy)
        basin = np.asarray(grid.catchment(x=x, y=y, fdir=fdir, xytype="coordinate"), dtype=bool)

    streams = np.asarray(acc > stream_min_area_km2 / cell_km2) & basin
    streams_r = Raster(streams.astype(bool), viewfinder=fdir.viewfinder)
    hand = np.asarray(grid.compute_hand(fdir, conditioned, streams_r, nodata_out=np.nan), dtype="float32")
    land = basin & (arr > 0)                      # exclude the sea and no-data
    hand = np.where(land & np.isfinite(hand), np.maximum(hand, 0), np.nan).astype("float32")
    return {"hand": hand, "basin": land, "streams": streams & land, "acc": np.asarray(acc),
            "outlet_xy": (float(x), float(y))}
