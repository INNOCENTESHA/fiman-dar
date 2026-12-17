from fiman import backtest

TH = {"watch": 50, "warning": 80, "evacuate": 120}


def _hours(day, values):
    return [f"{day}T{h:02d}:00" for h in range(len(values))], values


def test_daily_max_uses_rolling_window_across_midnight():
    t1, v1 = _hours("2024-04-24", [0] * 18 + [10] * 6)   # 60 mm in the evening
    t2, v2 = _hours("2024-04-25", [10] * 3 + [0] * 21)   # 30 mm after midnight
    d = backtest.daily_max_24h(t1 + t2, v1 + v2)
    assert d["2024-04-24"] == 60.0
    assert d["2024-04-25"] == 90.0   # window 18:00 to 02:00 spans midnight


def test_events_group_consecutive_days_and_keep_peak():
    days = {"2024-04-23": (10, "A"), "2024-04-24": (60, "A"), "2024-04-25": (90, "B"),
            "2024-04-26": (20, "A"), "2024-05-04": (130, "C")}
    evs = backtest.events(days, TH)
    assert [(e["start"], e["end"], e["level"], e["peak_mm"], e["point"]) for e in evs] == [
        ("2024-04-24", "2024-04-25", "warning", 90, "B"),
        ("2024-05-04", "2024-05-04", "evacuate", 130, "C"),
    ]


def test_summary_and_markdown():
    days = {"2023-01-01": (55, "A"), "2024-04-25": (90, "B"), "2024-06-01": (5, "A")}
    s = backtest.summarise(days, TH, top=2)
    assert s["events_per_year"] == {"watch": 0.5, "warning": 0.5, "evacuate": 0.0}
    assert s["wettest_days"][0] == {"day": "2024-04-25", "mm": 90, "point": "B", "level": "warning"}
    md = backtest.to_markdown(s)
    assert "| watch | 50 | 0.5 |" in md and "| 2024-04-25 | 90 | B | warning |" in md


def test_combine_takes_wettest_point():
    t, v = _hours("2024-04-25", [5] * 24)
    t2, v2 = _hours("2024-04-25", [1] * 24)
    res = [{"hourly": {"time": t, "precipitation": v}}, {"hourly": {"time": t2, "precipitation": v2}}]
    assert backtest.combine(res, [{"name": "A"}, {"name": "B"}]) == {"2024-04-25": (120.0, "A")}
