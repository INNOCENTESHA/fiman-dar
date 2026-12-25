import json
from pathlib import Path

import numpy as np
import pytest

from fiman.library import prone

ROOT = Path(__file__).parents[1]


def test_lower_ground_wins_and_radar_only_adds_places_away_from_rivers():
    row = lambda *v: np.array([v], dtype=bool)  # noqa: E731
    out = prone.combine([row(1, 1, 1, 0, 0), row(1, 1, 0, 0, 0), row(1, 0, 0, 0, 0)], row(1, 1, 1, 1, 0))
    assert out.tolist() == [[3, 2, prone.RADAR, prone.RADAR, 0]]


def test_land_without_a_river_is_marked_not_checked_unless_something_is_known():
    row = lambda *v: np.array([v], dtype=bool)  # noqa: E731
    out = prone.combine([row(1, 0, 0, 0)] * 3, row(0, 1, 0, 0), row(1, 1, 1, 0))
    assert out.tolist() == [[3, prone.RADAR, prone.UNCHECKED, 0]]


def test_small_patches_without_a_river_stay_blank():
    mask = np.zeros((40, 40), dtype=bool)
    mask[:10, :10] = True  # 0.16 km2
    mask[20:25, 20:25] = True  # 0.04 km2
    kept = prone.large(mask, 40)
    assert kept[:10, :10].all() and kept.sum() == 100


def test_water_along_the_edge_of_a_radar_picture_is_left_out():
    seen = np.full((200, 200), 180, dtype="uint16")
    seen[:, 100:] = 260
    seen[10, 10] = 178  # one picture more or less is no edge
    near = prone.near_edge(seen, 20)
    assert near[50, 99] and near[50, 150] and not near[50, 20] and not near[10, 10]


def test_survey_is_only_kept_as_totals():
    transform = pytest.importorskip("affine").Affine(100, 0, 4367000, 0, -100, -758000)
    warp = pytest.importorskip("pyproj").Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)

    def home(col, answer):
        lon, lat = warp.transform(*(transform * (col + 0.5, 0.5)))
        return {"geometry": {"coordinates": [lon, lat]}, "properties": {"experience": answer, "street": "x"}}

    classes = np.array([[3, 0, 2]], dtype="uint8")
    homes = [home(0, "yes"), home(0, "no"), home(1, "no"), home(2, None)]
    got = prone.survey_totals(homes, classes, transform)
    assert got == [{"class": 0, "homes": 1, "flooded": 0}, {"class": 1, "homes": 0, "flooded": 0},
                   {"class": 2, "homes": 0, "flooded": 0}, {"class": 3, "homes": 2, "flooded": 1}]


def test_published_classes_agree_with_residents():
    info = json.loads((ROOT / "web/prone/prone.json").read_text(encoding="utf-8"))
    share = [s["flooded"] / s["homes"] for s in info["survey"]]
    assert share == sorted(share) and share[0] < 0.05 and share[3] > 0.8
    assert set(info) == {"pictures", "colours", "stages_m", "radar_seasons", "survey"}
    assert all((ROOT / "web/prone" / p["file"]).exists() for p in info["pictures"])
