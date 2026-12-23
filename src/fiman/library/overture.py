"""Buildings, roads, facilities and waterways from Overture Maps (open data on AWS, no account).

Overture combines OpenStreetMap with Microsoft and Google building footprints and is published
as GeoParquet, so a whole region can be read in one pass with DuckDB. This avoids the shared
Overpass servers, which refuse large or repeated downloads.
"""

from __future__ import annotations

import re
import sys

import numpy as np

BUCKET = "overturemaps-us-west-2"
LIST_URL = f"https://{BUCKET}.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/"
FACILITY_PATTERN = (r"school|college|university|kindergarten|preschool|hospital|clinic|medical|"
                    r"doctor|health|pharmacy|police|fire_department|fire_station|church|mosque|"
                    r"temple|place_of_worship|religious|market")


def latest_release() -> str:
    import requests

    xml = requests.get(LIST_URL, timeout=60).text
    releases = sorted(re.findall(r"<Prefix>release/([0-9][^<]*)/</Prefix>", xml))
    if not releases:
        raise RuntimeError("no Overture release found")
    return releases[-1]


def _connect():
    import duckdb

    con = duckdb.connect()
    con.sql("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    return con


def _source(release: str, theme: str, kind: str) -> str:
    return (f"read_parquet('s3://{BUCKET}/release/{release}/theme={theme}/type={kind}/*', "
            f"hive_partitioning=1)")


def _within(bbox) -> str:
    w, s, e, n = (float(v) for v in bbox)
    return f"bbox.xmin >= {w} AND bbox.xmax <= {e} AND bbox.ymin >= {s} AND bbox.ymax <= {n}"


def buildings(bbox, release: str, con=None) -> tuple[np.ndarray, np.ndarray]:
    """Centre (lon, lat) of every building footprint inside bbox [w, s, e, n]."""
    con = con or _connect()
    rows = con.sql(f"SELECT (bbox.xmin + bbox.xmax) / 2, (bbox.ymin + bbox.ymax) / 2 "
                   f"FROM {_source(release, 'buildings', 'building')} WHERE {_within(bbox)}").fetchnumpy()
    lon, lat = (np.asarray(v, dtype=float) for v in rows.values())
    print(f"overture buildings: {len(lon)}", file=sys.stderr)
    return lon, lat


def roads(bbox, release: str, con=None) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """(class, lons, lats) for every road segment inside bbox."""
    import shapely

    con = con or _connect()
    rows = con.sql(f"SELECT class, geometry FROM {_source(release, 'transportation', 'segment')} "
                   f"WHERE subtype = 'road' AND {_within(bbox)}").fetchall()
    out = []
    for cls, wkb in rows:
        g = shapely.from_wkb(bytes(wkb))
        parts = getattr(g, "geoms", [g])
        for part in parts:
            xy = np.asarray(part.coords)
            if len(xy) > 1:
                out.append((cls or "", xy[:, 0], xy[:, 1]))
    print(f"overture road segments: {len(out)}", file=sys.stderr)
    return out


def facilities(bbox, release: str, con=None) -> list[tuple[float, float, dict]]:
    """(lon, lat, tags) for schools, health sites, police, fire, worship and markets."""
    con = con or _connect()
    src = _source(release, "places", "place")
    cols = {c[0] for c in con.sql(f"DESCRIBE SELECT * FROM {src} LIMIT 0").fetchall()}
    cat = "categories.primary" if "categories" in cols else "basic_category"
    rows = con.sql(
        f"SELECT (bbox.xmin + bbox.xmax) / 2, (bbox.ymin + bbox.ymax) / 2, names.primary, {cat} "
        f"FROM {src} WHERE {_within(bbox)} AND regexp_matches(coalesce({cat}, ''), '{FACILITY_PATTERN}')"
    ).fetchall()
    print(f"overture facilities: {len(rows)}", file=sys.stderr)
    return [(float(lo), float(la), {"name": name or "", "amenity": c}) for lo, la, name, c in rows]


def waterways(bbox, release: str, con=None) -> list[dict]:
    """OpenStreetMap rivers, streams and canals that touch bbox: {class, name, geometry (lon/lat lines)}.

    Drains and ditches are left out: they are mostly roadside channels a metre or two wide, far below
    the 30 m terrain grid.
    """
    import shapely

    con = con or _connect()
    w, s, e, n = (float(v) for v in bbox)
    rows = con.sql(f"SELECT class, names.primary, geometry FROM {_source(release, 'base', 'water')} "
                   f"WHERE class IN ('river', 'stream', 'canal') AND bbox.xmin <= {e} AND bbox.xmax >= {w} "
                   f"AND bbox.ymin <= {n} AND bbox.ymax >= {s}").fetchall()
    out = [{"class": c, "name": name, "geometry": g} for c, name, wkb in rows
           if "Line" in (g := shapely.from_wkb(bytes(wkb))).geom_type]
    print(f"overture waterways: {len(out)}", file=sys.stderr)
    if not out:
        raise RuntimeError("no waterways found: check the Overture release")
    return out
