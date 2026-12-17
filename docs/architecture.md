# FIMAN architecture

Everything is open source and runs on hosted cloud services. No component and no
data is kept on a personal computer.

```
 Sentinel-1 (Copernicus) ──► Google Earth Engine ◄── GitHub Actions (daily + on demand)
                                    │ exports
                                    ▼
                         Google Cloud Storage  ──►  Public map (MapLibre, GitHub Pages)
                         (COG rasters, GeoJSON,         │
                          latest.json summary)          │
                                    │                   │
 IoT gauges (GSM/LoRaWAN) ──► Supabase PostGIS ◄────────┘
 Community reports (WhatsApp/USSD/SMS) ──┘   │
                                             ▼
                               Alert engine (thresholds.yaml)
                                             │ CAP 1.2 (sw/en), status Exercise until approved
                         ┌───────────────────┼──────────────────────┐
                         ▼                   ▼                      ▼
                 Africa's Talking SMS   Telegram/WhatsApp bots   TMA / national CAP feed
```

## Components

- `src/fiman/flood_mapping/`: Sentinel-1 change detection (`s1.py`), basin tracing from
  HydroBASINS (`basin.py`), export to Cloud Storage (`export.py`), CLI (`__main__.py`).
- `src/fiman/alerts/`: alert levels (`evaluate.py`), CAP builder (`cap.py`), Swahili and
  English text (`messages.py`), Africa's Talking SMS (`sms.py`).
- `src/fiman/forecast.py`: rainfall forecast check. Median of GFS, ECMWF IFS and ICON of the
  wettest 24 h across upper, middle and lower catchment points.
- `src/fiman/alerts/dispatch.py`: combines the flood map (if a scene is under 3 days old) and the
  forecast, prepares CAP + SMS, and sends after approval in the `alerts` environment.
- `supabase/functions/ussd/`: Swahili USSD menu (sign up by area, report flood depth,
  unsubscribe). Menu logic in `menu.ts` is pure and unit-tested.
- `supabase/functions/ingest-reading/`: authenticated endpoint for gauge readings.
- `supabase/migrations/`: database schema with public read access (open data) and
  service-role-only writes.
- `web/`: public map in Swahili.
- `config/`: AOI, detection settings and alert thresholds.

## Safety

Alert thresholds in `config/alerts/thresholds.yaml` are placeholders. They must be agreed
with TMA and the Wami/Ruvu Basin Water Board, and every CAP message stays at status
`Exercise` until a named person at the issuing authority approves `Actual` alerts.

## Next steps

1. Validate the Sentinel-1 maps against the April 2024 and May 2025 floods and Ramani Huria
   flood reports; tune thresholds.
2. Hydraulic scenario library: LISFLOOD-FP runs for 10, 50 and 100 year storms on cloud
   runners, stored as COGs.
3. Add observed rainfall (GPM IMERG, TMA gauges) next to the forecast check.
4. Install the first gauges at Jangwani and Kigogo, reporting to the `ingest-reading` function,
   and add water level to the alert assessment.
5. Show verified community reports on the public map.
