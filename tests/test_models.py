import numpy as np

from fiman.models import lisflood as lf


def test_hyetograph_sums_and_peaks():
    r = lf.hyetograph(120, 24, 12, 3)
    assert len(r) == 24 and abs(sum(r) - 120) < 0.01
    assert max(r) == r[11] or max(r) == r[12]


def test_rain_file_format():
    txt = lf.rain_file([1.0, 2.0], 5).splitlines()
    assert txt[1] == "4 hours" and txt[2] == "1.0000 0" and txt[-1] == "0.0000 5"


def test_par_and_bci():
    par = lf.par_file("rain_50mm", 108000, 8.3e-7)
    assert "acceleration" in par and "rainfall rain_50mm.rain" in par and "sim_time 108000" in par
    assert lf.bci_file(0, 0, 10, 20).splitlines()[2] == "W 0 20 FREE"


def test_asc_roundtrip_and_classes(tmp_path):
    a = np.array([[0.0, 0.2], [0.6, np.nan]], dtype="float32")
    lf.write_asc(tmp_path / "a.asc", a, 0, 0, 30)
    b = lf.read_asc(tmp_path / "a.asc")
    assert b.shape == (2, 2) and np.isnan(b[1, 1]) and abs(b[1, 0] - 0.6) < 1e-6
    assert lf.classify(b, [0.15, 0.3, 0.5]).tolist() == [[0, 1], [3, 0]]


def test_manning_grid():
    wc = np.array([[50, 10], [99, 80]])
    n = lf.manning_grid(wc, {"default": 0.06, "classes": {50: 0.035, 10: 0.1, 80: 0.03}})
    assert n.tolist() == [[np.float32(0.035), np.float32(0.1)], [np.float32(0.06), np.float32(0.03)]]


def test_rain_file_short_run_stays_increasing():
    lines = lf.rain_file([1.0] * 24, 2).splitlines()[2:]
    times = [float(x.split()[1]) for x in lines]
    assert times == sorted(times) and len(set(times)) == len(times) and times[-1] == 2
