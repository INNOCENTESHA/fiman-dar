"""Burn mapped rivers and streams into a terrain raster, so that derived rivers follow them.

GLO-30 sees roofs, trees and bridge decks as ground, and the coastal plain is almost flat, so
rivers traced from it alone stray from their real beds. Lowering the cells under OpenStreetMap's
waterways before working out where water flows keeps it in the mapped channel. The burned raster is
only for flow directions: heights, slopes and depths always come from the original terrain.
"""

from __future__ import annotations

import numpy as np


def cells(lines, shape: tuple[int, int], affine, project=None) -> np.ndarray:
    """Mask of the grid cells touched by the lines; project(x, y) converts lon/lat to the grid's CRS."""
    from rasterio.features import rasterize

    if project is not None:
        import shapely

        lines = [shapely.transform(g, lambda xy: np.column_stack(project(xy[:, 0], xy[:, 1]))) for g in lines]
    if not lines:
        return np.zeros(shape, dtype=bool)
    return rasterize(((g, 1) for g in lines), out_shape=shape, transform=affine, all_touched=True) == 1


def burn(dem: np.ndarray, streams: np.ndarray, depth_m: float) -> np.ndarray:
    """Terrain lowered by depth_m under the streams, for flow directions only."""
    return np.where(streams, dem - depth_m, dem).astype(dem.dtype)
