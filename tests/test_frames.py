import numpy as np
import rasterio

from fiman.models import frames

BBOX = [38.70, -7.30, 39.60, -6.35]


def test_depth_and_speed_survive_the_picture():
    d = np.array([[0.05, 0.2, 0.5], [1.0, 3.0, np.nan]])
    e = np.array([[1.0, 0.3, -1.2], [0.0, 2.5, 1.0]])
    n = -e / 2
    dd, ee, nn = frames.decode(frames.encode(d, e, n, 0.15))
    wet = np.nan_to_num(d) >= 0.15
    assert (dd[~wet] == 0).all() and (ee[~wet] == 0).all()
    assert np.allclose(dd[wet], d[wet], atol=0.02)
    assert np.allclose(ee[wet], e[wet], atol=0.05) and np.allclose(nn[wet], n[wet], atol=0.05)


def test_speed_on_faces_becomes_east_and_north():
    vx, vy = np.full((4, 6), 0.4), np.full((5, 5), 0.3)  # to the east, down the rows
    e, n = frames.centre_speed(vx, vy)
    assert e.shape == n.shape == (4, 5) and np.allclose(e, 0.4) and np.allclose(n, -0.3)


def test_downhill_check_knows_which_way_is_down():
    r, c = np.mgrid[0:20, 0:20]
    level = 100.0 - r - 2 * c  # falls to the south and, more, to the east
    e, n, wet = np.full(level.shape, 1.0), np.full(level.shape, -0.5), np.ones(level.shape, bool)
    assert frames.downhill_share(level, e, n, wet) == 1.0
    assert frames.downhill_share(level, -e, -n, wet) == 0.0


def test_tiles_join_without_gaps_or_overlap(tmp_path):
    from fiman.models import forecast_flood as ff

    reg = frames.region(BBOX, 600)
    seen = np.zeros((reg["height"], reg["width"]), int)
    for t in ff.tiles(BBOX, 3, 3, 0.02):
        r, c, lon, lat = frames.window(reg, t["core"])
        seen[r:r + lat.size, c:c + lon.size] += 1
        code = np.full((3, lat.size, lon.size), t["id"] + 1, "uint8")
        np.savez_compressed(tmp_path / f"frames_{t['id']}.npz", row=r, col=c, hours=np.array([24, 26]),
                            h24=code, h26=code)
    assert seen.max() == 1 and seen[:-1, :-1].min() == 1  # only the outermost edge may fall outside
    done = frames.merge(tmp_path, reg, tmp_path / "out")
    assert [d["hour"] for d in done] == [24, 26]
    with rasterio.open(tmp_path / "out" / done[0]["file"]) as src:
        a = src.read()
    assert a.shape == (3, reg["height"], reg["width"]) and set(np.unique(a[:, :-1, :-1])) == set(range(1, 10))
