from fiman import config, forecast


def _resp(gfs, ecmwf, icon):
    n = len(gfs)
    return {"hourly": {
        "time": [f"2026-04-20T{h % 24:02d}:00" for h in range(n)],
        "precipitation_gfs_seamless": gfs,
        "precipitation_ecmwf_ifs025": ecmwf,
        "precipitation_icon_seamless": icon,
    }}


def test_max_rolling_sum_handles_gaps_and_noise():
    assert forecast.max_rolling_sum([1, None, -0.03, 2, 3], window=2) == (5.0, 3)
    assert forecast.max_rolling_sum([]) == (0.0, 0)


def test_median_of_models_sets_the_level():
    th = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
    zone = th["zones"]["msimbazi_lower"]["rainfall_24h_mm"]
    points = config.load_aoi("msimbazi")["rain_points"]
    dry = _resp([0] * 48, [0] * 48, [0] * 48)
    # Upper catchment: GFS 96 mm, ECMWF 72 mm, ICON 24 mm in 24 h -> median 72 -> watch
    wet = _resp([4] * 24 + [0] * 24, [3] * 24 + [0] * 24, [1] * 24 + [0] * 24)
    result = forecast.assess([wet, dry, dry], points, zone)
    assert result["consensus_rain_24h_mm"] == 72.0
    assert result["max_rain_24h_mm"] == 96.0
    assert result["alert_level"] == "watch"
    assert result["models"]["gfs_seamless"]["point"] == "Pugu/Kisarawe"
    upper = result["points"][0]
    assert upper["median_24h_mm"] == 72.0 and upper["rain_24h_mm"]["icon_seamless"] == 24.0
    assert result["points"][2]["median_24h_mm"] == 0.0


def test_one_outlier_model_does_not_trigger():
    th = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
    zone = th["zones"]["msimbazi_lower"]["rainfall_24h_mm"]
    points = config.load_aoi("msimbazi")["rain_points"]
    r = _resp([10] * 24, [0] * 24, [0] * 24)
    assert forecast.assess([r, r, r], points, zone)["alert_level"] is None
