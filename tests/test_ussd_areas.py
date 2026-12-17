"""The USSD menu's areas must match the hotspots and zones in config."""

import re
from pathlib import Path

from fiman import config

MENU = Path(__file__).resolve().parents[1] / "supabase/functions/ussd/menu.ts"


def test_ussd_areas_match_config():
    text = MENU.read_text(encoding="utf-8")
    areas = re.findall(r'name: "([^"]+)", zone_id: "([^"]+)", lon: ([\d.-]+), lat: ([\d.-]+)', text)
    hotspots = {h["name"]: (h["lon"], h["lat"]) for h in config.load_aoi("msimbazi")["hotspots"]}
    zones = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")["zones"]
    assert {a[0] for a in areas} == set(hotspots)
    for name, zone, lon, lat in areas:
        assert zone in zones
        assert hotspots[name] == (float(lon), float(lat))
