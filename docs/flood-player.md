# The flood player

The public map can play a flood: how far the water reaches, how deep it is, how fast it moves, where it
is going and how dangerous it is. All of it comes from one model run, so the layers always agree.

## Where the numbers come from

LISFLOOD-FP 8.2 solves shallow-water flow on a 60 or 90 m grid (`forecast_flood.py`). The mainland runs in eight pieces, and
each is one or more **whole river basins** (`config/flood_domains.geojson`), so no river is cut. [Unguja](islands.md)
has two pieces, and Pemba one. Rain comes from the last 2 days
and the next 3 days of Open-Meteo. What soaks in is taken off first with the SCS curve number (land cover, soil, roofs
and paving, and the rain of the 5 days before), the same method as [the catchments](catchment-response.md). The
rest falls on every cell. The first version let water soak away at 3 mm an hour for as long as it stood, which drained the
floods themselves. The run is repeated every 3 hours
when some place gets 10 mm or more in 24 hours; the mainland and each island are decided apart. Depth and speed are saved every 2 hours and packed into one small
picture per step (`src/fiman/models/frames.py`), which `web/flood.js` unpacks and draws.

The terrain is a 30 m satellite surface model, in which bridges, trees and embankments stand across the rivers like dams.
Without a correction the model held up to 7 m of water behind them. So the mapped rivers (OpenStreetMap) are first
opened: along each river, a cell higher than the one upstream is lowered to its level. Closed hollows up to 0.1 km² are
filled, because most are errors of the terrain. Everything else stays as it is.

| On the map | What it is |
|---|---|
| Extent | cells with 0.15 m of water or more, at the time shown |
| Depth | water depth at that time, not the maximum of the run |
| Speed | average speed over the depth, from the model's flow between cells |
| White lines | drift with the modelled flow; they move faster where the water does, but not at true speed |
| Danger | depth and speed together, classes H1 to H6 of the Australian guideline 7-3 (H5 and H6 joined) |

| Danger class shown | Guideline limits: depth x speed, depth, speed |
|---|---|
| Low (H1) | 0.3 m²/s, 0.3 m, 2 m/s |
| Small cars (H2) | 0.6 m²/s, 0.5 m, 2 m/s |
| Cars, children, elderly (H3) | 0.6 m²/s, 1.2 m, 2 m/s |
| Everyone (H4) | 1.0 m²/s, 2 m, 2 m/s |
| People and buildings (H5, H6) | anything above |

"Now" follows the clock: between two saved steps the map blends them, and it moves on every minute.

## Replaying a past flood

April 2024 and Cyclone Hidaya use the same model with NOAA CMORPH satellite rain. To run one again, start the "Flood forecast"
workflow by hand with the event `apr` or `hid`. The dates are in `config/models.yaml`.

## How well it fits

The April 2024 replay was compared with about 34,600 household interviews near the Msimbazi (2017 to 2018, [Climate Risk
Database](https://crd.resilienceacademy.ac.tz/), CC BY 4.0), which asked whether the home had ever flooded. The modelled water, 0.3 m or deeper, reaches 35% of the homes
that had flooded and 2% of those that never had. The interviews cover all earlier floods, not this one, so the first figure
cannot reach 100%. Where the map shows water is therefore more certain than where it shows none.

## Limits

- It is a forecast from rain, not a measurement. No sensor or camera sees the water.
- The Ruvu is not modelled: its floods come down 300 km of river, not from rain on the lower plain.
- Every piece gets one rain series, the mean over its area.
- A 60 or 90 m grid cannot show single streets, drains, culverts or bridges, and speeds in narrow channels are smoothed.
- The terrain is a surface model: houses and trees are partly in it.
- Satellites also miss some short, heavy bursts, so a replay can show less water than there was.
- The map does not trigger public alerts.

Source for the danger classes: Australian Institute for Disaster Resilience (2017),
[Guideline 7-3 Flood Hazard](https://knowledge.aidr.org.au/media/3518/adr-guideline-7-3.pdf).
