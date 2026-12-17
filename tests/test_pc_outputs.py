import numpy as np
import pytest

pytest.importorskip("rasterio")
from affine import Affine  # noqa: E402

from fiman.flood_mapping import pc  # noqa: E402

# 20 m grid in UTM 37S whose top-left corner is near Jangwani.
AFFINE = Affine(20, 0, 530000, 0, -20, 9247000)


def test_polygons_are_wgs84_in_dar():
    mask = np.zeros((50, 50), dtype=bool)
    mask[10:20, 10:20] = True
    fc = pc.polygons(mask, AFFINE, "EPSG:32737", 20)
    assert len(fc["features"]) == 1
    lon, lat = fc["features"][0]["geometry"]["coordinates"][0][0]
    assert 39.2 < lon < 39.4 and -6.9 < lat < -6.7
    assert fc["features"][0]["properties"]["area_m2"] == 40000


def test_hotspot_status_finds_flood_at_point():
    from pyproj import Transformer

    mask = np.zeros((100, 100), dtype=bool)
    mask[40:60, 40:60] = True
    x, y = AFFINE * (50, 50)
    lon, lat = Transformer.from_crs("EPSG:32737", "EPSG:4326", always_xy=True).transform(x, y)
    out = pc.hotspot_status(mask, AFFINE, "EPSG:32737", [{"name": "X", "lon": lon, "lat": lat}], 20, 100)
    assert out == [{"name": "X", "flooded_fraction": 1.0}]
