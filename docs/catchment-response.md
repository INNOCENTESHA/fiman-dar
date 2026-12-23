# Why every catchment gets its own flood response

The same rain does not make the same flood everywhere. This page explains how FIMAN Dar es Salaam
turns rain into peak flow for ten catchments, one by one, what supports the method, and what does
not support it yet. Settings are in `config/catchments.yaml`, code in `src/fiman/catchments/`.

**Status: uncalibrated.** No river-flow measurements were available. Use the results to compare
catchments and wetness, not as design flows. They are advisory and do not trigger public alerts.

## What was missing

The alert dispatcher uses one set of rain totals (50, 80 and 120 mm in 24 hours) for the whole
region. That assumes Tegeta (51 km²) and Mzinga (895 km²) respond alike, and that 50 mm on dry
ground is as dangerous as 50 mm after a wet week.

## Method

1. **Outline.** Each catchment is traced upstream from its river mouth on Copernicus GLO-30 terrain.
2. **Time of concentration (Tc)**, the time for water to arrive from the farthest point. Formulas
   are known to disagree widely (Grimaldi et al., 2012; Michailidi et al., 2018), so five are
   used: Giandotti, Kirpich, Bransby-Williams, NRCS lag and the velocity method. The median is
   used and the spread is reported.
3. **Lag time** = 0.6 Tc (NRCS): from the middle of the runoff-producing rain to the peak.
4. **Runoff.** USDA curve numbers are applied to each combination of land cover (ESA WorldCover
   2021) and soil group (iSDAsoil texture), not to a catchment average.
5. **Antecedent soil moisture.** Rain over the previous five days moves the curve number smoothly
   between dry (I), normal (II) and wet (III). For the growing season the SCS classes change at
   36 and 53 mm.
6. **Peak flow.** A Clark unit hydrograph uses the catchment's own time-area curve, so its shape
   and the position of the city within it matter. Storage is set to 0.3 Tc, which reproduces the
   standard SCS unit peak within 7% for Tc of 4 to 20 hours.
7. **Rain by place.** Rain is read separately for the lower, middle and upper part.
8. **Thresholds.** The 2, 5 and 20-year flows of each catchment are its Watch, Warning and
   Evacuate levels. The model is run backwards to find the rain that reaches them on dry, normal
   and wet ground. This is the flash flood guidance idea (Georgakakos, 2006; Norbiato et al., 2008).

Design rain is `h = K(T) x 36.44 x d^0.25` mm from the airport record (De Paola et al., 2014), with
areal reduction as in the 2018 Deltares model.

## Results

| Catchment | Area (km²) | Longest path (km) | Built-up | Tc, median (h) | Tc, five methods (h) | Lag (h) |
|---|--:|--:|--:|--:|--:|--:|
| Mapinga coast river * | 565.7 | 109.7 | 2% | 26.8 | 25 to 47 | 16.1 |
| Mpiji | 455.7 | 108.1 | 6% | 24.1 | 22 to 47 | 14.4 |
| Boko / Mbweni * | 96.5 | 25.2 | 17% | 8.8 | 6 to 11 | 5.3 |
| Tegeta | 51.3 | 24.4 | 31% | 7.7 | 5 to 11 | 4.6 |
| Mbezi | 59.8 | 28.8 | 32% | 8.5 | 6 to 13 | 5.1 |
| Msimbazi (whole) | 262.9 | 51.2 | 38% | 12.9 | 12 to 22 | 7.8 |
| Upper Msimbazi (Kinyerezi) | 152.8 | 34.9 | 18% | 8.9 | 8 to 15 | 5.3 |
| Kizinga | 253.5 | 49.3 | 46% | 13.9 | 10 to 20 | 8.3 |
| Mzinga | 895.2 | 115.7 | 8% | 28.1 | 24 to 48 | 16.9 |
| Kigamboni coast river * | 129.3 | 28.0 | 2% | 14.2 | 9 to 17 | 8.5 |

\* The outline comes from the terrain; the local river name still has to be confirmed.

**The same storm on every catchment: 80 mm in 6 hours, normal ground.** In the last column the same
80 mm falls on one part only.

| Catchment | Peak (m³/s) | Peak per km² | Hours from start of storm to peak | Peak if the rain falls only on the lower / middle / upper part |
|---|--:|--:|--:|--:|
| Mapinga coast river * | 196 | 0.35 | 21.0 | 122 / 146 / 52 |
| Mpiji | 181 | 0.40 | 17.5 | 79 / 144 / 61 |
| Boko / Mbweni * | 117 | 1.22 | 9.75 | 25 / 97 / 39 |
| Tegeta | 72 | 1.41 | 8.25 | 29 / 54 / 17 |
| Mbezi | 67 | 1.12 | 10.75 | 18 / 39 / 40 |
| Msimbazi (whole) | 241 | 0.92 | 13.0 | 67 / 193 / 107 |
| Upper Msimbazi (Kinyerezi) | 172 | 1.13 | 10.0 | 73 / 120 / 69 |
| Kizinga | 237 | 0.94 | 14.0 | 102 / 170 / 94 |
| Mzinga | 308 | 0.34 | 24.25 | 157 / 232 / 126 |
| Kigamboni coast river * | 105 | 0.81 | 13.25 | 23 / 91 / 30 |

**Effect of ground wetness**

| Catchment | 25-year peak: dry | normal | wet | 24 h rain to reach Watch: dry | normal | wet | 24 h rain to reach Evacuate: wet |
|---|--:|--:|--:|--:|--:|--:|--:|
| Mapinga coast river * | 176 | 389 | 562 | 113 | 70 | 48 | 90 |
| Mpiji | 158 | 334 | 470 | 112 | 71 | 49 | 92 |
| Boko / Mbweni * | 98 | 199 | 274 | 116 | 74 | 52 | 97 |
| Tegeta | 64 | 122 | 164 | 115 | 75 | 54 | 100 |
| Mbezi | 61 | 117 | 163 | 115 | 75 | 54 | 98 |
| Msimbazi (whole) | 215 | 402 | 539 | 109 | 72 | 52 | 96 |
| Upper Msimbazi (Kinyerezi) | 141 | 295 | 407 | 116 | 73 | 51 | 96 |
| Kizinga | 227 | 397 | 516 | 107 | 72 | 53 | 98 |
| Mzinga | 277 | 608 | 867 | 112 | 70 | 48 | 90 |
| Kigamboni coast river * | 89 | 190 | 266 | 117 | 74 | 51 | 95 |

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
| Msimbazi area (km²) | 268 (Deltares, 2018) | 263 |
| Tc, main Msimbazi branch (h) | 9.8, for 173 km² (World Bank, 2016) | 8.9, for 153 km² |
| 25-year peak at the mouth (m³/s) | 350 to 600 (Deltares) | 402 normal, 539 wet |
| 25-year runoff share | 0.51 dry, 0.66 wet (Deltares) | 0.33 dry, 0.58 normal, 0.77 wet |
| 26 October 2017 peak (m³/s), dry start | almost 400 (Deltares) | 305 |
| 26 October 2017 runoff share, dry start | 0.35 (Deltares) | 0.38 |

For October 2017, FIMAN used the 151 mm recorded at Ardhi University over the whole catchment, with a
design-storm pattern. Station totals ranged from 105 to 213 mm, which gives 148 to 557 m³/s.

These are comparisons with other **models**. The Deltares authors also had too few flow records to
calibrate theirs. Agreement shows the results are plausible, not that they are correct.

## Known weaknesses

- **Soil is the largest uncertainty tested.** iSDAsoil puts 77 to 99% of each catchment in soil
  group C. The World Bank study used group B for the whole city. Treating those soils as B lowers the
  25-year normal-ground peak from 402 to 248 m³/s for Msimbazi and from 608 to 362 for Mzinga. The
  World Bank study also describes Kizinga and Mzinga as well-drained sand, which the soil map does not
  show, so their flows may be too high.
- Tc alone moves the Msimbazi 25-year peak between 269 and 434 m³/s. The formulas were mostly
  developed on much smaller catchments, so Mzinga, Mpiji and Mapinga are the least certain.
- Design rain comes from one station, at the airport.
- NRCS no longer recommends five-day rain as a measure of wetness and treats the dry-to-wet range as
  general variability. It is used here because rain is available everywhere and soil-moisture
  measurements are not.
- Floodplain storage, bridges, blocked culverts, tide and baseflow are not included.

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
- Data: Copernicus GLO-30, ESA WorldCover 2021, iSDAsoil, Open-Meteo.

## Live on the public map

The map and the dashboard do not wait for the scheduled jobs. `web/live.js` holds the same equations and
runs in the visitor's browser: it asks Open-Meteo for the rain of the last 6 days and the next 3 days when
the page opens and every 10 minutes after that, and works out the flow in each catchment. `tests/test_live.py`
checks that it gives the same numbers as the Python model.

What the page shows depends on what is happening: a flood level reached now, one expected within 3 days,
rain falling now, or no event. "Rain falling now" means at least 0.5 mm in the last hour over a catchment,
or rain over it in the newest Meteosat picture (EUMETSAT H SAF H63, one every 15 minutes, about half an hour old).

| Input | What it is |
|---|---|
| Open-Meteo hourly rain | weather models, including for past hours; not a rain gauge |
| EUMETSAT H63 | rain rate estimated from satellite; used to show where it is raining, not in the flow |
| ERA5 | rain record for replaying a past event; often understates short, heavy bursts |

Replaying 23 April 2024 with ERA5 rain brings four catchments to Watch (Mapinga, Mpiji, Mzinga, Kigamboni);
Cyclone Hidaya on 4 May 2024 brings none, as the ground was dry before it and ERA5 spreads its rain over many hours. River levels are still not
measured anywhere, so the flow stays an estimate until gauges exist. Public alerts do not use these results.
