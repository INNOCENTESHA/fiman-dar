# Flood-prone areas

The map section "Flood-prone areas" shows where floods are likely in general, not where one is expected today.
It is one picture, `web/prone/prone.png`, made by `src/fiman/library/prone.py`.

## What the classes mean

| Class | Rule | Homes near the Msimbazi that had ever been flooded |
|---|---|--:|
| High risk | up to 1 m above the nearest river | 83% of 6,242 |
| Medium risk | 1 to 3 m | 43% of 3,816 |
| Lower risk | 3 to 5 m | 14% of 2,702 |
| Outside | more than 5 m | 3% of 21,901 |
| Water seen by satellite | elsewhere, new water in at least 2 of 12 rainy seasons | not covered by the survey |
| Not checked (grey) | land that drains straight to the sea, with no mapped river | only 1 home asked |

- **Height above the nearest river** comes from the Copernicus GLO-30 surface model, with OpenStreetMap rivers
  burned in (the same data as "What if the river rises?").
- **Satellite water** comes from 383 Sentinel-1 radar pictures from October 2015 to December 2026
  (`src/fiman/flood_mapping/history.py`). Each is compared with the dry season before it. Cells within 1.2 km of
  the edge of a radar picture are left out, because false water lines up there.

- **Grey is not "safe".** On about 160 km² of coast, such as Msasani, Masaki and Upanga, water runs straight to the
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

- Outside the Msimbazi wards nothing has been checked with residents.
- Agreement is weaker away from the main valley. In several blocks of about 1 km with few floods, under half of
  the flooded homes are found: those floods come from drains and small channels, which this map does not know.
- Satellite water also includes salt pans, wet farmland and new smooth surfaces such as earthworks.
