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


def test_domains_join_without_wiping_each_other(tmp_path):
    reg = frames.region(BBOX, 600)
    west, east = [38.7, -7.3, 39.3, -6.35], [39.0, -7.3, 39.6, -6.35]  # their boxes overlap
    for k, core in enumerate((west, east), start=1):
        r, c, lon, lat = frames.window(reg, core)
        code = np.zeros((3, lat.size, lon.size), "uint8")
        inside = lon < 39.15 if k == 1 else lon >= 39.15
        code[:, :, inside] = k
        np.savez_compressed(tmp_path / f"frames_{k}.npz", row=r, col=c, hours=np.array([24, 26]),
                            h24=code, h26=code)
    done = frames.merge(sorted(tmp_path.glob("frames_*.npz")), reg, tmp_path / "out")
    assert [d["hour"] for d in done] == [24, 26]
    with rasterio.open(tmp_path / "out" / done[0]["file"]) as src:
        a = src.read()
    assert a.shape == (3, reg["height"], reg["width"]) and set(np.unique(a[:, :-1, :-1])) == {1, 2}
