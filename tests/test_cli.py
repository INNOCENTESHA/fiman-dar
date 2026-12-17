import datetime as dt

from fiman import config
from fiman.flood_mapping.__main__ import build_parser, resolve_windows


def test_event_windows_from_args():
    args = build_parser().parse_args(["--event-start", "2024-04-18", "--event-end", "2024-05-01"])
    event, baseline = resolve_windows(args, config.load_flood_config())
    assert event.as_ee() == ("2024-04-18", "2024-05-01")
    assert baseline.start == dt.date(2023, 6, 1)
