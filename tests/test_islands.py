"""Unguja and Pemba: their settings, the files the page keeps for them, and the switch between the areas."""

import json
import shutil
import subprocess

import numpy as np
import pytest

from fiman import config
from fiman.catchments import hydrology as hy

ROOT = config.REPO_ROOT


@pytest.mark.parametrize("region", config.ISLANDS)
def test_island_settings_replace_only_what_they_name(region):
    main = config.load_yaml(config.CONFIG_DIR / "catchments.yaml")
    own = config.region_settings("catchments", region)
    assert own["curve_numbers"] == main["curve_numbers"] and own["idf"] != main["idf"]
    assert own["local"] == {}  # what is known about the Mbezi says nothing about an island
    w, s, e, n = config.load_aoi(region)["bbox"]
    assert own["bbox"] == [w, s, e, n] == config.region_settings("basins", region)["terrain_bbox"]
    assert all(w < o["lon"] < e and s < o["lat"] < n for o in own["catchments"])
    # no alert zone: nothing about an island can reach the public alerts
    assert "alert_zone" not in config.load_aoi(region)


def test_mainland_settings_stay_the_same():
    assert config.region_settings("catchments") == config.load_yaml(config.CONFIG_DIR / "catchments.yaml")
    assert config.web_folder("prone") == ROOT / "web" / "prone"
    assert config.web_folder("prone", "pemba") == ROOT / "web" / "prone" / "pemba"
    assert config.web_folder("catchments", "pemba") == ROOT / "web" / "data" / "pemba" / "catchments"


def test_zanzibar_rain_curve_is_close_to_the_published_table():
    # East African Meteorological Department, Technical Memorandum 17, table 8: mm in 1, 3 and 6 hours
    table = {2: (49, 68, 80), 5: (62, 97, 118), 10: (71, 116, 143), 20: (79, 135, 167), 50: (90, 159, 199)}
    idf = config.region_settings("catchments", "unguja")["idf"]
    for years, row in table.items():
        assert hy.idf_depth(idf, (1, 3, 6), years) == pytest.approx(row, rel=0.15)
    assert hy.idf_depth(idf, 24, 45) == pytest.approx(247, rel=0.05)  # the wettest day in 32 years


@pytest.mark.parametrize("region", config.ISLANDS)
def test_page_has_the_rain_and_the_flood_prone_map_of_the_island(region):
    w, s, e, n = config.load_aoi(region)["bbox"]
    main = {p.name for p in config.web_folder("rain").glob("*.json")}
    assert {p.name for p in config.web_folder("rain", region).glob("*.json")} == main
    month = json.loads((config.web_folder("rain", region) / "2024-04.json").read_text(encoding="utf-8"))
    assert min(month["lat"]) < s + 0.08 and max(month["lat"]) > n - 0.08
    assert min(month["lon"]) < w + 0.08 and max(month["lon"]) > e - 0.08
    prone = json.loads((config.web_folder("prone", region) / "prone.json").read_text(encoding="utf-8"))
    assert "survey" not in prone  # the household survey was made in Dar es Salaam only
    (south, west), (north, east) = prone["pictures"][0]["bounds"]
    assert s - 0.05 < south < north < n + 0.05 and w - 0.05 < west < east < e + 0.05


def test_rivers_are_not_traced_on_coral_rock_or_beside_mapped_ones():
    pytest.importorskip("rasterio")
    from affine import Affine
    from shapely.geometry import LineString

    from fiman.library import basins

    tr = Affine(0.01, 0, 39.0, 0, -0.01, -6.0)
    rock = [[39.05, -6.0], [39.10, -6.0], [39.10, -6.10], [39.05, -6.10]]
    part = basins.without_streams({"hand": np.ones((10, 10), "float32"), "transform": tr}, [rock])
    assert np.isnan(part["hand"][:, 5:]).all() and (part["hand"][:, :5] == 1).all()

    def line(lat, x0=39.0, x1=39.10):
        return {"type": "LineString", "coordinates": [[x0, lat], [x1, lat]]}

    ground = {"ways": [{"geometry": LineString([(39.0, -6.02), (39.10, -6.02)])}],
              "fine": {"traced": [line(-6.0205), line(-6.05)]}}
    feature, = basins.traced_rivers(ground, {"no_streams": [rock]})
    lons = np.array(feature["geometry"]["coordinates"])
    assert feature["properties"]["class"] == "traced"
    assert set(lons[:, 1]) == {-6.05} and lons[:, 0].max() == pytest.approx(39.05)


SWITCH = """
globalThis.location = { search: process.argv[2] };
const L = require(process.argv[1]);
console.log(JSON.stringify({ area: L.AREA, files: ["data/x.json", "prone/x.png", "rain/x.json"].map(L.file),
  links: L.areaSwitch("index.html", "en"),
  sw: L.nameOf({ id: "wete", name: "Wete river", name_sw: "Mto wa Wete" }, "sw") }));"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("search, area, folder", [("", "mainland", ""), ("?area=pemba", "pemba", "pemba/"),
                                                  ("?area=constructor", "mainland", "")])
def test_area_in_the_address_chooses_the_files(search, area, folder):
    out = subprocess.run(["node", "-e", SWITCH, str(ROOT / "web" / "live.js"), search], capture_output=True,
                         text=True, check=True)
    got = json.loads(out.stdout)
    assert got["area"]["id"] == area and got["sw"] == "Mto wa Wete"
    assert got["files"] == [f"data/{folder}x.json", f"prone/{folder}x.png", f"rain/{folder}x.json"]
    assert got["links"].count("<a ") == 3 and got["links"].count("aria-current") == 1
