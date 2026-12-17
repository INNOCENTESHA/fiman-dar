import numpy as np
import pytest

from fiman import config
from fiman.flood_mapping import detect

CFG = config.load_flood_config()


def _scene():
    base = np.full((60, 60), -8.0, dtype="float32")     # dry land backscatter
    event = base.copy()
    event[10:30, 10:30] = -20.0                          # new flood: 400 px
    event[50, 50] = -20.0                                # single speckle pixel
    return event, base


def test_detects_new_water_and_drops_speckle():
    event, base = _scene()
    mask = detect.detect(event, base, CFG, 20)
    assert mask[10:30, 10:30].all()
    assert not mask[50, 50]
    assert mask.sum() == 400


def test_masks_permanent_water_steep_and_high_ground():
    event, base = _scene()
    water = np.zeros_like(event)
    water[10:30, 10:20] = 95                             # half the patch is a permanent lake
    dem = np.full_like(event, 10.0)
    dem[20:30, 20:30] = 100                              # quarter is above max elevation
    mask = detect.detect(event, base, CFG, 20, dem=dem, water_occurrence=water)
    assert not mask[10:30, 10:20].any()
    assert not mask[22:28, 22:28].any()
    assert mask[10:18, 20:28].all()                     # away from the slope at the step


def test_permanent_dark_area_is_not_flood():
    event, base = _scene()
    base[10:30, 10:30] = -21.0                           # was already water in the dry season
    assert detect.detect(event, base, CFG, 20).sum() == 0


def test_db_and_despeckle_keep_nodata():
    lin = np.array([[0.1, 0.0], [np.nan, 1.0]], dtype="float32")
    db = detect.to_db(lin)
    assert np.isclose(db[0, 0], -10) and np.isnan(db[0, 1]) and db[1, 1] == 0
    out = detect.despeckle(np.full((9, 9), -10.0), 50, 20)
    assert np.allclose(out, -10)


def test_fraction_within():
    mask = np.zeros((21, 21), dtype=bool)
    mask[:, :11] = True
    assert 0.5 < detect.fraction_within(mask, 10, 10, 5) < 0.65


def test_min_elevation_drops_tidal_flats():
    from fiman import config as fconfig
    from fiman.flood_mapping import detect as d

    cfg = fconfig.load_flood_config()
    ev = np.full((20, 20), -20.0)
    base = np.full((20, 20), -8.0)
    dem = np.full((20, 20), 10.0)
    dem[:, :10] = 0.5  # tidal flat on the left half
    mask = d.detect(ev, base, cfg, 20, dem=dem)
    assert not mask[:, :10].any() and mask[:, 11:].all()  # column 10 is the slope at the step


def test_exclusion_mask_marks_boxes():
    pytest.importorskip("pyproj")
    pytest.importorskip("affine")
    from affine import Affine

    from fiman.flood_mapping.pc import exclusion_mask

    aff = Affine(0.01, 0, 39.0, 0, -0.01, -6.3)  # EPSG:4326 grid, 0.01 degree cells
    m = exclusion_mask({"exclude_boxes": [[39.25, -6.55, 39.6, -6.35]]}, aff, "EPSG:4326", (40, 60))
    assert m[10, 40] and not m[10, 5] and not m[35, 40]
