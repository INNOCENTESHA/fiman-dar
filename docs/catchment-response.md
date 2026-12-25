# Why every catchment gets its own flood response

The same rain does not make the same flood everywhere. This page explains how FIMAN Dar es Salaam
turns rain into peak flow for ten catchments, one by one, what supports the method, and what does
not support it yet. Settings are in `config/catchments.yaml`, code in `src/fiman/catchments/`.

**Status: mostly uncalibrated.** Only the Mbezi has been compared with river readings (unpublished, April 2025),
and one of the two higher flows is missed. Use the results to compare catchments and wetness, not as design flows. They are advisory and do not trigger public alerts.

## What was missing

The alert dispatcher uses one set of rain totals (50, 80 and 120 mm in 24 hours) for the whole
region. That assumes Tegeta (51 km²) and Mzinga (895 km²) respond alike, and that 50 mm on dry
ground is as dangerous as 50 mm after a wet week.

## Method

1. **Outline.** Each catchment is traced upstream from its river mouth on Copernicus GLO-30 terrain.
   OpenStreetMap's rivers, streams and canals (read through Overture Maps) are first **burned in**:
   the cells under them are lowered by 10 m, so the water follows the mapped channel. See
   [Following the mapped rivers](#following-the-mapped-rivers).
2. **Time of concentration (Tc)**, the time for water to arrive from the farthest point. Formulas
   are known to disagree widely (Grimaldi et al., 2012; Michailidi et al., 2018), so five are
   used: Giandotti, Kirpich, Bransby-Williams, NRCS lag and the velocity method. The median is
   used and the spread is reported. For the Mbezi, a local study of the river gives 5.6 and 6.8 hours (SCS lag
   and Kirpich); their mean, 6.2, replaces the median of 8.7 and shortens every travel time in that catchment.
3. **Lag time** = 0.6 Tc (NRCS): from the middle of the runoff-producing rain to the peak.
4. **Runoff.** USDA curve numbers are applied to each combination of land cover (ESA WorldCover
   2021) and soil group (iSDAsoil texture), not to a catchment average. Built-up land is split into
   65% roofs and paving, which shed rain at once whatever the soil's state, and 35% open ground. These
   are the parts that TR-55 averages in its 1/8-acre residential row; averaging them hides the
   runoff from small storms.
5. **Antecedent soil moisture.** Rain over the previous five days moves the curve number smoothly
   between dry (I), normal (II) and wet (III), except on roofs, paving and water. For the growing season the SCS classes change at
   36 and 53 mm.
6. **Sub-catchments.** Each catchment is split along its main river into 7 to 9 sub-catchments (80 in all).
   Each has its own rain, soil moisture, land cover, soil and Tc. The live pages ask for rain at 49 places
   for them, about 5 km apart, because the rain forecast itself is no finer.
7. **Peak flow.** Each sub-catchment gets a Clark unit hydrograph with its own time-area curve. Storage is
   set to 0.3 Tc, which reproduces the standard SCS unit peak within 7% for Tc of 4 to 20 hours. Its flow
   then travels down the river to the outlet (Muskingum routing, x = 0.25, travel time from the velocity
   method), where all the flows are added. The Mbezi also carries 1.1 m³/s between floods, from unpublished local
   readings in April; the other rivers have no readings, so their flow between floods is left at zero.
8. **Thresholds.** The 2, 5 and 20-year flows of each catchment are its Watch, Warning and
   Evacuate levels. The model is run backwards to find the rain that reaches them on dry, normal
   and wet ground. This is the flash flood guidance idea (Georgakakos, 2006; Norbiato et al., 2008).

Design rain is `h = K(T) x 36.44 x d^0.25` mm from the airport record (De Paola et al., 2014), with
areal reduction as in the 2018 Deltares model.

## Following the mapped rivers

GLO-30 sees roofs, trees and bridge decks as ground, and the coastal plain is almost flat, so rivers
traced from it alone leave their real beds. Burning fixes the direction of flow. The lowered terrain is
used **only** for that: heights, slopes and flood depths come from the original terrain. The same is done
for the "Will your home flood?" water levels (`src/fiman/library/`).

| Mapped river and stream cells within 60 m of a modelled channel (0.5 km² or more upstream) | |
|---|--:|
| terrain alone | 71% |
| burned by 5 m | 88% |
| burned by 10 m (used) | 90% |
| burned by 20 m | 90% |

What changed: the river called Mapinga here reaches the sea about 1.5 km south-east of where the terrain
put it, so its outlet was moved. Msimbazi grew from 262.9 to 263.6 km², Mbezi from 59.8 to 61.9 and
Kizinga from 253.5 to 260.0; the others changed by less than 2%. Most normal-ground 25-year peaks
moved by about 3% or less, Msimbazi by 5% and Kizinga by 8%.

Limits: about 870 km of mapped drains and ditches are left out, because most are a metre or two wide and
the grid cells are 30 m. Streams missing from OpenStreetMap still follow the terrain. The rain-driven depth
forecast (LISFLOOD-FP) uses the original terrain, because lowered cells would hold water that is not there.

## Results

| Catchment | Area (km²) | Longest path (km) | Built-up | Tc, median (h) | Tc, five methods (h) | Lag (h) |
|---|--:|--:|--:|--:|--:|--:|
| Mapinga coast river * | 557.3 | 108.4 | 2% | 26.3 | 24 to 46 | 15.8 |
| Mpiji | 455.7 | 105.5 | 6% | 23.4 | 22 to 46 | 14.1 |
| Boko / Mbweni * | 96.3 | 25.1 | 18% | 8.8 | 6 to 11 | 5.3 |
| Tegeta | 51.2 | 24.4 | 31% | 7.7 | 5 to 11 | 4.6 |
| Mbezi | 61.9 | 28.8 | 33% | 6.2 | 6 to 13 | 3.7 |
| Msimbazi (whole) | 263.6 | 48.2 | 38% | 12.4 | 11 to 20 | 7.4 |
| Upper Msimbazi (Kinyerezi) | 152.8 | 33.4 | 18% | 8.6 | 7 to 14 | 5.2 |
| Kizinga | 260.0 | 48.8 | 46% | 13.8 | 10 to 20 | 8.3 |
| Mzinga | 895.2 | 113.1 | 8% | 27.6 | 23 to 46 | 16.6 |
| Kigamboni coast river * | 129.3 | 27.7 | 2% | 14.0 | 9 to 17 | 8.4 |

\* The outline comes from the terrain; the local river name still has to be confirmed.

**The same storm on every catchment: 80 mm in 6 hours, normal ground.** In the last column the same
80 mm falls on one part only (a third of the area: nearest the outlet, in the middle, or farthest from it).

| Catchment | Peak (m³/s) | Peak per km² | Hours from start of storm to peak | Peak if the rain falls only on the lower / middle / upper part |
|---|--:|--:|--:|--:|
| Mapinga coast river * | 265 | 0.48 | 17.25 | 121 / 139 / 69 |
| Mpiji | 243 | 0.53 | 13.0 | 191 / 171 / 84 |
| Boko / Mbweni * | 170 | 1.76 | 8.0 | 66 / 60 / 59 |
| Tegeta | 109 | 2.13 | 6.25 | 62 / 51 / 27 |
| Mbezi | 128 | 2.07 | 6.75 | 63 / 48 / 58 |
| Msimbazi (whole) | 347 | 1.32 | 11.75 | 169 / 97 / 145 |
| Upper Msimbazi (Kinyerezi) | 248 | 1.62 | 7.75 | 108 / 114 / 89 |
| Kizinga | 313 | 1.20 | 11.5 | 177 / 146 / 105 |
| Mzinga | 397 | 0.44 | 16.5 | 239 / 272 / 152 |
| Kigamboni coast river * | 146 | 1.13 | 11.0 | 57 / 60 / 53 |

**Effect of ground wetness**

| Catchment | 25-year peak: dry | normal | wet | 24 h rain to reach Watch: dry | normal | wet | 24 h rain to reach Evacuate: wet |
|---|--:|--:|--:|--:|--:|--:|--:|
| Mapinga coast river * | 219 | 471 | 681 | 112 | 70 | 49 | 90 |
| Mpiji | 207 | 433 | 605 | 112 | 71 | 49 | 92 |
| Boko / Mbweni * | 142 | 272 | 372 | 113 | 74 | 53 | 98 |
| Tegeta | 100 | 174 | 232 | 108 | 75 | 55 | 101 |
| Mbezi | 119 | 192 | 261 | 104 | 75 | 56 | 100 |
| Msimbazi (whole) | 312 | 529 | 703 | 103 | 72 | 53 | 97 |
| Upper Msimbazi (Kinyerezi) | 197 | 395 | 545 | 113 | 73 | 52 | 96 |
| Kizinga | 312 | 480 | 623 | 95 | 72 | 55 | 98 |
| Mzinga | 334 | 714 | 1026 | 110 | 70 | 48 | 89 |
| Kigamboni coast river * | 117 | 253 | 353 | 118 | 74 | 51 | 96 |

What this means for FIMAN:

- One regional 24-hour threshold cannot be right for both dry and wet ground. The 50 mm Watch level
  is close to the modelled wet-ground value in every catchment, but about half the dry-ground value.
- The 120 mm Evacuate level is higher than the modelled wet-ground value in every catchment (90 to
  100 mm). After a wet week, it could come too late.
- Wetness changes the threshold much more than the choice of catchment does. The catchment mainly
  changes **how large** the peak is and **when** it comes: lag runs from about 5 to 17 hours.
  Part of this is by design: levels are return periods at normal ground, so the normal-ground 24-hour
  threshold always sits near the 2-year airport rain. The dry and wet shifts are the new information.

These findings do not change the public thresholds. TMA and the Wami/Ruvu Basin Water Board
should agree any change.

## Checks against published Msimbazi work

| Check | Published | FIMAN |
|---|--:|--:|
| Msimbazi area (km²) | 268 (Deltares, 2018) | 264 |
| Tc, main Msimbazi branch (h) | 9.8, for 173 km² (World Bank, 2016) | 8.6, for 153 km² |
| 25-year peak at the mouth (m³/s) | 350 to 600 (Deltares) | 529 normal, 703 wet |
| 25-year runoff share | 0.51 dry, 0.66 wet (Deltares) | 0.39 dry, 0.59 normal, 0.76 wet |
| 26 October 2017 peak (m³/s), dry start | almost 400 (Deltares) | 425 |
| 26 October 2017 runoff share, dry start | 0.35 (Deltares) | 0.43 |

For October 2017, FIMAN used the 151 mm recorded at Ardhi University over the whole catchment, with a
design-storm pattern. Station totals ranged from 105 to 213 mm, which gives 227 to 749 m³/s.

These are comparisons with other **models**. The Deltares authors also had too few flow records to
calibrate theirs. Agreement shows the results are plausible, not that they are correct.

## Check against river readings: Mbezi

The Mbezi was compared with a small set of river readings from April 2025, which are not published. With satellite
rain, the shorter time of concentration and the flow between floods, the model comes closer to them than before. It
still misses one of the two higher flows, on a day when the satellite shows almost no rain, and rises too early in the
other. The time of concentration was **not** fitted to the readings; the flow between floods was. One small flood in
one river cannot prove a model.

## Check against reported floods

No river levels were published for these floods, so this only asks whether the model gives a warning at the right time.

| Reported flood | Rain used | What the model gives |
|---|---|---|
| 21 January 2024: the Msimbazi overflowed and [Jangwani was cordoned off](https://english.news.cn/africa/20240122/9b278399f18c46a893395a27f80f776a/c.html) | NOAA CMORPH | Msimbazi at Watch (307 m³/s) that afternoon; seven of ten rivers at Watch or above |
| 22 to 23 April 2024: [Jangwani closed](https://thecitizen.co.tz/tanzania/news/national/key-roads-in-dar-es-salaam-closed-due-to-ongoing-heavy-rains-4600474) | NOAA CMORPH | **Three days late.** Low flow on 22 April; Msimbazi reaches Warning on 25 and 26 April |
| 17 December 2026: the Msimbazi and Ng'ombe burst their banks, [Jangwani road closed](https://watchers.news/2026/12/17/dar-es-salaam-floods-tanzania/) | NOAA near-real-time satellite blend | **Missed.** Msimbazi stays below Watch (117 to 134 m³/s); only Boko / Mbweni reaches Watch |
| The same flood | The blend raised to match the airport gauge | Msimbazi at Warning (464 m³/s), eight other rivers at Evacuate |

On 17 December 2026 TMA had [measured 89 mm at the airport by 9:00](https://allafrica.com/stories/202612180223.html).
The satellite blend shows 35 mm there for the 24 hours to that time. The third row multiplies all rain from 9:00 on
16 December by 89/35, everywhere, because only one gauge was reported. So the main weakness that day was
the rain, not the river model: **measured rain from TMA gauges would improve the map more than any change to the model.**

## Known weaknesses

- **Soil is the largest uncertainty tested.** iSDAsoil puts 77 to 99% of each catchment in soil
  group C. The World Bank study used group B for the whole city. Treating those soils as B lowers the
  25-year normal-ground peak from 529 to 367 m³/s for Msimbazi and from 714 to 492 for Mzinga. The
  World Bank study also describes Kizinga and Mzinga as well-drained sand, which the soil map does not
  show, so their flows may be too high.
- **The sealed share of built-up land is an American figure (65%).** Mapped roofs (Overture) cover 24% of
  the built-up land in the Mbezi catchment; roads, yards and trodden earth are not mapped. With only
  24% sealed, the Msimbazi 25-year normal-ground peak is 548 m³/s if the rest is bare earth and 475 if
  it is lawn.
- Tc alone moves the Msimbazi 25-year peak between 376 and 581 m³/s. The formulas were mostly
  developed on much smaller catchments, so Mzinga, Mpiji and Mapinga are the least certain.
- **Splitting raised the peaks.** With one unit per catchment the Msimbazi 25-year normal-ground peak was 417 m³/s;
  with sub-catchments it is 529, inside the published 350 to 600, but the wet-ground 703 is above it. Splitting
  removes some of the smoothing of a single unit hydrograph, so the peak depends partly on how finely it is split.
- Travel time between sub-catchments comes from slope and an assumed channel, not from measured river sections.
- Design rain comes from one station, at the airport.
- NRCS no longer recommends five-day rain as a measure of wetness and treats the dry-to-wet range as
  general variability. It is used here because rain is available everywhere and soil-moisture
  measurements are not.
- Floodplain storage, bridges, blocked culverts, and tide are not included; baseflow is included only for the Mbezi.

## What would make it reliable

River levels with a rating curve at one site per catchment, and TMA or TAHMO hourly rain, for five or
more floods. Then Tc, storage and curve numbers can be fitted on some floods and tested on the others
(Nash-Sutcliffe, peak error and timing error).

## Sources

- World Bank (2016), Dar es Salaam green urban development report: [PDF](https://iris.unina.it/retrieve/1d41b12b-5145-4644-8180-8ae92712b02a/AfricanCities-DaresSalaamFinalESVreportDec2016_compressed.pdf). Rain curve, Tc, soil group, wetness classes.
- Deltares for the World Bank (2018), Hydrological and hydrodynamic model of the Msimbazi basin: [PDF](https://documents1.worldbank.org/curated/en/532691567573088477/pdf/Development-of-a-Hydrological-and-Hydrodynamic-Model-of-the-Msimbazi-Basin-Inception-Report.pdf).
- De Paola et al. (2014), rainfall curves for African cities, as cited in the World Bank report.
- Norbiato et al. (2008), Flash flood warning based on rainfall thresholds and soil moisture conditions, [Journal of Hydrology](https://www.sciencedirect.com/science/article/pii/S0022169408004587).
- Georgakakos (2006), Analytical results for operational flash flood guidance, Journal of Hydrology 317.
- Grimaldi et al. (2012), Time of concentration: a paradox in modern hydrology, Hydrological Sciences Journal.
- Michailidi et al. (2018), Timing the time of concentration: shedding light on a paradox, Hydrological Sciences Journal.
- USDA, TR-55 and National Engineering Handbook part 630 (curve numbers, lag, unit hydrograph).
- Data: Copernicus GLO-30, ESA WorldCover 2021, iSDAsoil, Open-Meteo, rivers and streams © OpenStreetMap contributors (ODbL) through Overture Maps.

## Live on the public map

The map and the dashboard do not wait for the scheduled jobs. `web/live.js` holds the same equations and
runs in the visitor's browser: it asks Open-Meteo for the rain of the last 7 days and the next 3 days when
the page opens and every 10 minutes after that, and works out the flow in each sub-catchment and at the river mouth.
Choosing a catchment on the map shows the 24-hour rain on each of its parts. `tests/test_live.py`
checks that it gives the same numbers as the Python model.

What the page shows depends on what is happening: a flood level reached now, one expected within 3 days,
rain falling now, or no event. "Rain falling now" means at least 0.5 mm in the last hour over a catchment,
or rain over it in the newest Meteosat picture (EUMETSAT H SAF H63, one every 15 minutes, about half an hour old).

| Input | What it is |
|---|---|
| Open-Meteo hourly rain | weather models, including for past hours; not a rain gauge |
| EUMETSAT H63 | rain rate estimated from satellite; used to show where it is raining, not in the flow; the map shows it only inside the river basins |
| NOAA CMORPH | satellite rain adjusted to gauges, 8 km, for replaying dates from December 2022 to May 2026, without April 2026 (`web/rain/`, made by `src/fiman/satrain.py`) |
| ERA5 | rain record for later dates; often understates short, heavy bursts |

Replaying 23 April 2024 with satellite rain brings all ten catchments to Warning or above between 25 and 27 April;
with ERA5 only three reached Watch. Cyclone Hidaya on 4 May 2024 brings only the
Kigamboni river to Watch, as the ground was dry before it. River levels are still not
measured anywhere, so the flow stays an estimate until gauges exist. Public alerts do not use these results.
