# Flood-prone areas

The map section "Flood-prone areas" shows where floods are likely in general, not where one is expected today.
It is made by `src/fiman/library/prone.py` and saved in `web/prone/`.

## What it covers

Whole river basins, from ridge to sea (`src/fiman/library/basins.py`), not a district, a region or a square. Every river
that reaches the area around Dar es Salaam is followed up to its ridges on a terrain window of about 340 x 250 km:
about 24,500 km², of which the Ruvu is 17,600 km². The Rufiji only touches the south-west corner and is left out. The Ruvu is drawn on a coarser grid
(100 m instead of 40 m). Dashed outlines on the map are basins of 50 km² or more **without** a flood-flow estimate.

## What the classes mean

| Class | Rule | Homes near the Msimbazi that had ever been flooded |
|---|---|--:|
| High risk | up to 1 m above the nearest river | 82% of 5,979 |
| Medium risk | 1 to 3 m | 45% of 3,982 |
| Lower risk | 3 to 5 m | 15% of 2,797 |
| Outside | more than 5 m | 3% of 21,903 |
| Water seen by satellite | elsewhere, new water in at least 2 of 12 rainy seasons | not covered by the survey |
| Not checked (grey) | land that drains straight to the sea, with no mapped river | only 1 home asked |

- **Height above the nearest river** comes from the Copernicus GLO-30 surface model, with OpenStreetMap rivers
  burned in (the same data as "What if the river rises?").
- **Satellite water** comes from 383 Sentinel-1 radar pictures from October 2015 to December 2026
  (`src/fiman/flood_mapping/history.py`). Each is compared with the dry season before it. Cells within 1.2 km of
  the edge of a radar picture are left out, because false water lines up there.
- Radar pictures were only searched inside 38.70 to 39.60 E and 6.35 to 7.30 S, so satellite water is missing further
  up the Ruvu and in the far south.
- **Grey is not "safe".** Along the coast, such as Msasani, Masaki and Upanga, water runs straight to the
  sea, so there is no river to measure height from. Patches under 0.1 km² are left blank.

## The check with residents

The [Dar es Salaam Historical Flood Extent](https://crd.resilienceacademy.ac.tz/catalogue/#/dataset/727) survey asked
34,661 households, in wards along the Msimbazi and its streams, whether their home had ever been flooded. It was
collected by Ramani Huria in 2017 and 2018 and is published in the Climate Risk Database under CC BY 4.0. The classes were
**not** drawn from it, but the class limits were chosen while looking at it. Only totals are kept here, because the
points are people's homes.

| Compared with the same homes | Flooded homes found | Dry homes wrongly marked |
|---|--:|--:|
| Up to 2 m above the river | 81% | 7% |
| Up to 3 m above the river | 88% | 12% |
| Water model (LISFLOOD-FP), 160 mm of rain in 24 hours | 39% | 3% |
| Satellite radar alone (ten seasons) | 2% | under 1% |

So **radar alone cannot map floods inside this city**: a picture is taken only every 6 to 12 days, and water between
buildings and on roads does not show. The [2023 study of Dar es Salaam](https://doi.org/10.1080/19475705.2023.2202296)
found the same. Radar helps in open land, such as the Ruvu plain and the low ground of Kigamboni and Mkuranga.

## Limits

- Unguja and Pemba have no survey; how far their maps can be trusted is in [islands.md](islands.md).
- Outside the Msimbazi wards nothing has been checked with residents.
- Agreement is weaker away from the main valley. In several blocks of about 1 km with few floods, under half of
  the flooded homes are found: those floods come from drains and small channels, which this map does not know.
- Satellite water also includes salt pans, wet farmland and new smooth surfaces such as earthworks.
