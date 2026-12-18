"""Turn blocky raster-cell outlines into smooth flood shapes.

Polygons traced from a grid follow cell edges, so they look like staircases. We close
one-cell notches, then round the corners with Chaikin's corner cutting, which keeps every
shape within about a quarter of a cell of the original outline.
"""
from __future__ import annotations

import numpy as np


def _chaikin(coords: np.ndarray, iterations: int) -> np.ndarray:
    pts = coords[:-1] if np.allclose(coords[0], coords[-1]) else coords
    for _ in range(iterations):
        nxt = np.roll(pts, -1, axis=0)
        q = 0.75 * pts + 0.25 * nxt
        r = 0.25 * pts + 0.75 * nxt
        pts = np.empty((len(pts) * 2, 2))
        pts[0::2], pts[1::2] = q, r
    return np.vstack([pts, pts[:1]])


def smooth_polygon(poly, cell: float, iterations: int = 3, simplify: float | None = None):
    """Smoothed copy of a (multi)polygon traced from a grid with cells of size `cell`."""
    from shapely.geometry import MultiPolygon, Polygon

    if poly.is_empty:
        return poly
    # close one-cell gaps and notches without growing the outline
    poly = poly.buffer(cell * 0.5, quad_segs=2).buffer(-cell * 0.5, quad_segs=2)
    parts = list(poly.geoms) if isinstance(poly, MultiPolygon) else [poly]
    out = []
    for p in parts:
        if p.is_empty or len(p.exterior.coords) < 4:
            continue
        shell = _chaikin(np.asarray(p.exterior.coords)[:, :2], iterations)
        holes = [_chaikin(np.asarray(h.coords)[:, :2], iterations) for h in p.interiors
                 if len(h.coords) >= 4]
        sp = Polygon(shell, holes)
        if not sp.is_valid:
            sp = sp.buffer(0)
        if not sp.is_empty:
            out.append(sp)
    if not out:
        return Polygon()
    res = out[0] if len(out) == 1 else MultiPolygon(
        [g for o in out for g in (o.geoms if isinstance(o, MultiPolygon) else [o])])
    tol = cell * 0.15 if simplify is None else simplify
    return res.simplify(tol, preserve_topology=True) if tol > 0 else res
