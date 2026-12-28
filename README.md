# FIMAN Dar es Salaam

**Flood Inundation Mapping and Alert Network** for the Dar es Salaam region.
Open source (Apache 2.0) and fully cloud-hosted: no part of the system, and no data,
lives on anyone's personal computer.

> Coverage: all of Dar es Salaam (Kinondoni, Ubungo, Ilala, Temeke, Kigamboni) and the
> neighbouring parts of Pwani that drain into it (Bagamoyo, Kibaha, Kisarawe, Mkuranga and
> the lower Ruvu), set in [config/aoi/dar_es_salaam.yaml](config/aoi/dar_es_salaam.yaml).
> **Unguja and Pemba** have their own views of the map, chosen with a switch: river flow, flood-prone areas,
> satellite water and water depth, but no alerts yet ([docs/islands.md](docs/islands.md)).
> The Msimbazi basin (config/aoi/msimbazi.yaml) remains available for detailed studies.
>
> Status: early development. Alerts are produced with CAP status `Exercise` only;
> official warnings remain the role of the Tanzania Meteorological Authority (TMA).

## What it does

| Part | Where it runs | Status |
|---|---|---|
| Sentinel-1 flood extent mapping, **no account needed** (open data) | Microsoft Planetary Computer, run by GitHub Actions, shown on the public map | ✅ |
| Sentinel-1 flood mapping with basin outline and exposed population | Google Earth Engine, triggered by GitHub Actions | ✅ (needs Google account) |
| Flood maps (Cloud-Optimised GeoTIFF + GeoJSON) | Google Cloud Storage | ✅ |
| Sensor, report and alert database | Supabase (PostgreSQL + PostGIS) | schema ready |
| Rainfall forecast check (GFS, ECMWF, ICON via Open-Meteo), every 3 hours | GitHub Actions | ✅ |
| Alert dispatcher with human approval before sending | GitHub Actions environment `alerts` | ✅ |
| Swahili SMS alerts | Africa's Talking API | ✅ (needs account) |
| CAP 1.2 alert messages (Swahili + English) | GitHub Actions | ✅ |
| Sensor data endpoint | Supabase Edge Function | ✅ (needs project) |
| Public map (Swahili/English) with live rainfall forecast, refreshed every 3 hours | Leaflet + OpenStreetMap on GitHub Pages | ✅ |
| Resident sign-up and flood reports by USSD | Supabase Edge Function + Africa's Talking | ✅ (needs accounts) |
| **My location**: flood risk, water depth forecast, river and rain at the visitor's position or a place they touch; the position stays in the browser ([details](docs/my-location.md)) | Browser (`web/place.js`) | ✅ |
| "What if" inundation library (8 water levels, 0.5 to 5 m) with flooded buildings, roads, schools and clinics from OpenStreetMap, like NC FIMAN's map libraries | GitHub Actions (HAND from Copernicus GLO-30), shown on the public map with a slider | ✅ |
| **Flood-prone areas** in three classes, checked with 34,661 household answers near the Msimbazi | Height above the nearest river (Copernicus GLO-30) plus 12 rainy seasons of Sentinel-1 radar ([how it works](docs/flood-prone.md)) | ✅ |
| River gauges with NC FIMAN-style ratings (Normal, Monitor, Minor, Moderate, Major), trend and 7-day forecast peak | GloFAS virtual gauges via Open-Meteo, on the map and feeding alerts | ✅ |
| **Flood forecast driven by real rain**: rain of the last 2 days plus the next 3 days (Open-Meteo: ECMWF, GFS, ICON, hourly) less what soaks in, run over the terrain every 3 hours, only when 10 mm or more in 24 h has fallen or is forecast somewhere; flood depths, time of peak at hotspots, flooded buildings by district | LISFLOOD-FP in 8 pieces, each of whole river basins (without the Ruvu), run side by side on GitHub Actions, on the public map and the [dashboard](https://innocentesha.github.io/fiman-dar/dashboard.html) | ✅ |
| **Flood player**: how the water spreads and drains over time, with its depth, speed, direction and danger (AIDR guideline 7-3 classes); follows the clock, and replays April 2024 and Cyclone Hidaya | Frames of the same LISFLOOD-FP run every 2 hours ([how it works](docs/flood-player.md)), drawn in the browser by `web/flood.js` | ✅ |
| Heavy-rain flood depth scenarios (50, 80, 120, 160 mm in 24 h) with flooded area, buildings and hotspot depths | LISFLOOD-FP 8.2 (open source), on whole river basins at 60 or 90 m; what soaks in is taken off by land cover and soil; on GitHub Actions, on the public map | ✅ |
| River flow model for the Ruvu and Dar es Salaam rivers: 4 years of ERA5 weather plus the 10-day forecast, flow at each gauge | Wflow.jl 1.0.4 (Deltares, open source), daily on GitHub Actions, on the public map | ✅ (uncalibrated) |
| IoT water level and rain gauges | GSM/LoRaWAN to Supabase | planned |

See [docs/architecture.md](docs/architecture.md) for the full design, and [docs/case-studies.md](docs/case-studies.md) for what we borrowed from NC FIMAN and other flood warning systems. [docs/catchment-response.md](docs/catchment-response.md) explains why each catchment gets its own time of concentration, lag, soil wetness and rainfall thresholds.

## Flood mapping method

Change detection on Sentinel-1 radar, which sees through cloud:

1. Event images (latest 12 days, or chosen dates) are compared with a dry-season
   baseline (June to September) from the same satellite orbit.
2. Pixels whose backscatter drops by more than 3 dB and are darker than -15 dB are flagged.
3. Permanent water (JRC), slopes over 5° (Copernicus DEM) and land more than 15 m above
   the nearest drain (MERIT Hydro HAND) are removed, as are tiny speckle clusters.
4. On the account-free path the whole region is mapped; land below 2 m (sea, tidal flats,
   mangroves) and south Unguja are left out. With Earth Engine, the Msimbazi basin outline
   can be traced from HydroBASINS for a basin-only study.
5. Outputs: flood raster and polygons, flooded area, people exposed (WorldPop), and the
   flooded share around hotspots such as Jangwani and Kigogo.

The map covers whole river basins (`src/fiman/flood_mapping/wide.py`). Outside the city's box, older passes of the
last 12 days fill in what the newest one missed, and water counts only on flood-prone ground. The area, hotspots and
alert level are still those of the city's box.

All settings are in [`config/flood_mapping.yaml`](config/flood_mapping.yaml).

## Cloud setup (one time)

**Step-by-step guide with links: [docs/SETUP.md](docs/SETUP.md).**

Everything is configured in web consoles; nothing is installed locally.

1. **Google Cloud project** with the Earth Engine API enabled and the project
   [registered for Earth Engine](https://code.earthengine.google.com/register)
   (free for non-commercial and research use).
2. **Service account** with roles *Earth Engine Resource Writer* and
   *Storage Object Admin*. Create a JSON key in the console and paste it into the GitHub
   secret `EE_SERVICE_ACCOUNT_KEY`. Do not download it anywhere else.
3. **Cloud Storage bucket** (region `africa-south1` is closest) for outputs. To serve the
   public map, grant `allUsers` the *Storage Object Viewer* role and set CORS to allow GET.
4. In the GitHub repo, set Actions **variables** `GOOGLE_CLOUD_PROJECT` and `FIMAN_GCS_BUCKET`.
5. Enable **GitHub Pages** (Settings → Pages → Source: GitHub Actions) and put the bucket URL in
   [`web/config.js`](web/config.js).
6. Optional: create a **Supabase** project and run
   [`supabase/migrations/0001_init.sql`](supabase/migrations/0001_init.sql) in its SQL editor.

7. **Alerts:** create the environment `alerts` (Settings → Environments) and add yourself and
   the duty officer as **required reviewers**. No message is sent until one of them approves.
   Add secrets `AT_USERNAME` (use `sandbox` to test), `AT_API_KEY`, `AT_RECIPIENTS`
   (comma-separated numbers) and optionally `AT_SENDER_ID`. Messages are marked
   `ZOEZI/EXERCISE` until the variable `CAP_STATUS` is set to `Actual`, which should only
   happen once TMA has agreed the thresholds.
8. **USSD sign-up:** run `0003_subscribers.sql`, deploy the `ussd` Edge Function with secret
   `USSD_CALLBACK_KEY`, and in Africa's Talking create a USSD code whose callback is
   `https://<project>.supabase.co/functions/v1/ussd?key=<USSD_CALLBACK_KEY>`. Residents dial the
   code to sign up for their area, report flooding, or unsubscribe. Signed-up residents get
   only `Actual` alerts, never exercises. Add the variable `SUPABASE_URL` and the secret
   `SUPABASE_SERVICE_KEY` to GitHub so the dispatcher can reach them.
9. **Sensors:** run `supabase/migrations/0002_sensor_tokens.sql`, deploy the
   `ingest-reading` Edge Function, and store each sensor's token as a SHA-256 hash.

The forecast check works without any of this setup: it runs every 3 hours and shows the
expected rainfall in the run summary.

Then open **Actions → Flood mapping (Sentinel-1) → Run workflow**. To check the method on a
known event, enter `2024-04-18` and `2024-05-01` (the April 2024 floods).

## Developing in the cloud

Open the repo in **GitHub Codespaces** (Code → Codespaces → Create codespace). It is VS Code,
in the browser or in the VS Code desktop app, running on a GitHub cloud machine, so no data
lands on your computer. `.devcontainer/` installs the Python packages and compiles
LISFLOOD-FP automatically (about 5 minutes the first time). Then, in the VS Code terminal:

```bash
pytest                                   # tests, no credentials needed
python -m fiman.forecast                 # rainfall forecast for the region
python -m fiman.gauges                   # river gauges
python -m fiman.models.forecast_flood rain --storm 80 --out /tmp/rain.json   # then one group of river basins:
python -m fiman.models.forecast_flood tile --rain /tmp/rain.json --tile kizinga --bin ~/lisflood-bin/lisflood --out /tmp/tiles
python -m fiman.models.wflow build --dir /tmp/wflow && python -m fiman.models.wflow forcing --dir /tmp/wflow
julia -t 4 -e 'using Wflow; Wflow.run(ARGS[1])' /tmp/wflow/wflow_sbm.toml
python -m fiman.models.wflow report --dir /tmp/wflow --out /tmp/wflow/wflow.json
```

The storm takes some minutes with 4 cores. Codespaces is free for a limited number
of hours a month on personal accounts; stop the codespace when you are done.

## Flood models

- **LISFLOOD-FP** (University of Bristol, open source): rain falls on every 60 m cell of the
  central Dar domain (Kinondoni, Ilala, Temeke, Ubungo, Kigamboni) and flows over the
  Copernicus GLO-30 terrain. Friction comes from ESA WorldCover. Drains and culverts are
  not in the model, so depths are indicative. Settings: `config/models.yaml`.
- **Wflow** (Deltares, open source): the Ruvu, Msimbazi, Mbezi, Mpiji and Mzinga catchments
  at about 1 km, built from GLO-90 terrain with pyflwdir. Soil values are uniform for now
  and the model is not yet calibrated against measured river flow; that needs gauge data
  from the Wami-Ruvu Basin Water Board.

## Data sources

Copernicus Sentinel-1 and GLO-30 DEM (ESA/EU), JRC Global Surface Water, MERIT Hydro,
HydroSHEDS/HydroBASINS (WWF), WorldPop, OpenStreetMap / Ramani Huria, OpenFreeMap basemap.
Each keeps its own licence and attribution requirements.

## Licence

Apache License 2.0. See [LICENSE](LICENSE).
