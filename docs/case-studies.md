# How flood inundation mapping and alert networks are built: case studies and lessons for Dar es Salaam

This note compares FIMAN Dar es Salaam with established systems and lists what we adopt.
Sources are linked inline.

## 1. North Carolina FIMAN (USA), the reference design

Built after Hurricane Floyd (1999) by the NC Floodplain Mapping Program and NC Emergency
Management; software by ESP Associates (2009 to 2017, data work ongoing).
[ESP](https://espassociates.com/nc-flood-inundation-mapping-alert-network/) ·
[Esri ArcUser](https://www.esri.com/about/newsroom/arcuser/a-real-time-flood-warning-system) ·
[NCDOT fact sheet](https://connect.ncdot.gov/resources/PROTECT2026-NCSTRONG/Documents/FIMAN_GeneralInfo.pdf) ·
[FIMAN-T](https://climate.ncsu.edu/wp-content/uploads/2024/08/FIMANT_1pager.pdf)

How it works:

1. **Gauges first.** About 550 gauges at first, now over 800 (USGS plus state-owned), each reporting
   rain and stream level every 15 to 30 minutes by radio or satellite into one GIS database.
2. **Risk rating and trend per gauge.** Every reading is compared with that gauge's thresholds
   (Normal, Monitor, Minor, Moderate, Major) and the previous reading (rising, constant, falling).
   National Weather Service forecast peaks are shown next to it.
3. **Pre-computed inundation map libraries.** More than 250 riverine and coastal libraries, with
   a flood extent for each stage step at each gauge. A live reading or forecast picks the matching
   map, so no model has to run during the emergency. NexFIM joins maps between gauges into one
   seamless extent and archives each one, so an event's maximum extent can be replayed.
4. **Impacts, not just water.** Extents are overlaid on building data (type, value, first-floor
   elevation) to give depth and estimated damage per building, rolled up by community. FIMAN-T
   adds road depth over LiDAR road elevations, bridge hydraulic performance, evacuation routes and
   PDF reports.
5. **Two audiences.** A gauge view for the public (status pins, "what if the river reaches X"
   scenarios, email alerts when a gauge changes state) and a river-system view for emergency
   managers.

## 2. Iowa Flood Information System (USA)

[IFIS features](https://iowafloodcenter.uiowa.edu/features) ·
[sensors](https://iowafloodcenter.uiowa.edu/ifis)

- About 300 **low-cost stream-stage sensors built in-house** and mounted on bridges, filling gaps
  between official gauges.
- Community inundation map libraries for more than 20 towns, linked to sensor stages.
- Rainfall tracker, watershed delineation on click, an embeddable alert widget and an open web
  service API.

## 3. NOAA Office of Water Prediction FIM (USA, open source)

[NOAA-OWP/inundation-mapping](https://github.com/NOAA-OWP/inundation-mapping) ·
[HAND method](https://water.noaa.gov/about/FIMResourceInfo.html)

- Uses **Height Above Nearest Drainage (HAND)** from a DEM plus synthetic rating curves to turn
  a forecast river level or flow into a flood extent anywhere, not only where detailed hydraulic
  models exist.
- "CatFIM" libraries give an extent for each flood category threshold and for every foot between.
- All code is open source.

## 4. AlertCommunities, Accra (Ghana)

[About](https://alertcommunities.org/gh/about)

- Solar-powered water-level stations **on the drains themselves** (pilot of 15 in Kaneshie and
  Circle, aiming for 30 to 60 minutes of warning), rainfall models and **community reports
  verified by the responsible agency** (NADMO).
- Alerts by SMS, WhatsApp, sirens and trained community wardens.
- A plan for long-term funding: licences to the government, sensor data for parametric insurance,
  and grants.

## 5. Global open forecasts

- **GloFAS** (Copernicus): daily river discharge forecasts and 1984-onwards reanalysis, free
  without a key through the [Open-Meteo Flood API](https://open-meteo.com/en/docs/flood-api).
  Small urban rivers like the Msimbazi (about 270 km²) are near the limit of its grid.
- **Google Flood Hub**: AI river forecasts up to 7 days, with a free
  [API](https://developers.google.com/flood-forecasting) (key needed) including "virtual gauges".

## 6. Msimbazi Basin Development Project (Dar es Salaam)

World Bank, 2022 to 2028
([project](https://worldbank.org/en/brief/2023/03/24/msimbazi-basin-development-project),
[GFDRR story](https://gfdrr.org/en/feature-story/msimbazi-basin-long-term-integrated-approach-flood-risk-management-and-urban)).
Flood resilience works in the lower basin. More than 300 residents and students were trained to
map flood risk with drones, GPS and mobile apps. Any gauges or models it installs should feed
FIMAN Dar.

## Comparison and what we adopt

| Capability | NC FIMAN | FIMAN Dar before | Action |
|---|---|---|---|
| Gauge network with risk rating and trend | 800+ gauges, 5 levels, trend | Sensor table only | **Add gauge registry with NC-style levels and trend; start with GloFAS virtual gauges** |
| Pre-computed inundation library | 250+ libraries per gauge stage | None | **Build a HAND-based library (NOAA method) for the Msimbazi, 0.5 to 5 m** |
| Impacts (buildings, roads, facilities) | Buildings, damage, roads, bridges | People exposed (Earth Engine only) | **Count OSM buildings, road km, schools and clinics flooded per stage** |
| What-if scenarios | Stage slider per gauge | None | **"What if" slider on the public map** |
| Observed flood extent | Gauge-derived | Sentinel-1 radar | Keep, it is our advantage where gauges are missing |
| Rainfall forecast trigger | NWS forecasts | GFS, ECMWF, ICON consensus | Keep |
| Alerts | Email per gauge state change | SMS, USSD by area, CAP, approval step | Add gauge state change as a trigger |
| Community reports | Not core | USSD reports | Show verified reports on the map (next) |
| Low-cost sensors | Iowa bridge sensors | Endpoint ready | Pilot ultrasonic sensors at Jangwani and Kigogo bridges |
| Event replay and maximum extent | NexFIM archive | Not yet | Archive each satellite map (next) |

Limits to keep in mind: HAND libraries are only as good as the DEM. The 30 m Copernicus DEM
smooths drains and buildings, so libraries should be checked against past flood marks and
redone with drone or LiDAR terrain (as NC FIMAN did with statewide LiDAR) once available.
