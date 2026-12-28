# Unguja and Pemba

The map and the statistics page show one area at a time: the mainland, Unguja or Pemba. The switch at the top changes
the address (`?area=unguja`, `?area=pemba`), so each view can be linked to. Settings are in
[config/aoi/unguja.yaml](../config/aoi/unguja.yaml) and [config/aoi/pemba.yaml](../config/aoi/pemba.yaml); the methods
are those of the mainland unless this page says otherwise.

## What each island has

| Layer | Unguja | Pemba |
|---|---|---|
| River flow from live rain ([method](catchment-response.md)) | 5 rivers, 325 km² | 10 rivers, 368 km² |
| Flood-prone areas ([method](flood-prone.md)) | west and centre; the rest is "not checked" | whole island |
| "What if the river rises?", rain forecast, newest satellite water, past rain | yes | yes |
| Water depth forecast, replays and "What if heavy rain falls?" (LISFLOOD-FP, [method](flood-player.md)) | whole island, 60 m grid; less certain on the coral rock | whole island, 60 m grid |
| Main-river gauges (GloFAS), Wflow | no | no |
| Public alerts | no: thresholds for the islands have not been agreed with anyone | no |

GloFAS cells are about 5 km wide, too coarse for rivers this short.

## What is different on the islands

- **Few mapped rivers.** OpenStreetMap has 23 river and stream lines on Unguja and 23 on Pemba, most of them short. The
  map also draws the courses traced from the Copernicus GLO-30 terrain, dotted, so that they are not taken for mapped rivers.
- **River names are not confirmed.** Mwera and Zingwe-Zingwe are named in reports, but not with a position. The others
  are called after a place on them.
- **Coral rock.** The east and south of Unguja are porous limestone "with no streams"
  ([Sikat 2011](https://www.itc.nl/library/papers_2011/msc/wrem/sikat.pdf)). A terrain model draws rivers there that do not
  exist, so this ground is grey, "not checked". The line follows the coral-rock bush in ESA WorldCover and is approximate.
- **Depth model.** Pemba runs as one piece and Unguja as two: the west and centre, and the coral rock. An island runs when
  some place on it gets 10 mm or more in 24 hours. On the coral rock the ground takes in water like the most open soils
  (hydrologic group A), whatever the soil map says: of a storm of 160 mm, 21 mm runs off there and 94 mm in the west. Rain of
  the days before does not make it shed more. Both are assumptions; no measured infiltration was found for this rock. Water that crosses the line between the
  two pieces is taken as gone.
  As on the mainland, the rivers drawn on the map are first opened through false dams in the terrain. Here most of them are
  traced from that same terrain, not mapped.
- **Sinking streams.** The Mwera, the largest stream, and several in the middle of Unguja sink into the ground. The model
  carries all their water to the coast, so its flows there are probably too high. The highest published flows are 5.7 m³/s
  for the Mwera and 1.6 m³/s for the Zingwe-Zingwe (Halcrow 1994, April to May, quoted by Sikat). They are not
  flood peaks, and cannot be used to calibrate the model.
- **Rain for the flood levels** comes from 32 years of recorder charts at Zanzibar: 1, 3 and 6 hours in table 8 of
  [East African Meteorological Department Technical Memorandum 17](https://edepot.wur.nl/485325), fitted within 14%, with the
  wettest day of the record, 247 mm. No such table was found for Pemba, so it uses the same one.

- **Much is grey.** 58% of Unguja and 28% of Pemba have no river to measure from, and are "not checked". Grey is not "safe".
- **Satellite water** comes from 383 (Unguja) and 554 (Pemba) Sentinel-1 pictures, October 2015 to December 2026.
- **Schools and clinics** come from Overture Maps, which lists very few on the islands (1 in the mapped flood ground of
  Pemba), so their counts under "What if the river rises?" are far too low.

## How it compares with floods that were reported

The rain-to-flow model was run with satellite rain (NOAA CMORPH) for six floods reported on Unguja
([risk assessment, UNDP 2025](https://www.undp.org/sites/g/files/zskgke326/files/2025-04/zanzibar_disaster_risk_financing_and_insurance_assessment_report.pdf);
[Zanzibar disaster commission](https://maafaznz.go.tz)):

| Reported flood | Highest level of the model, up to 5 days away | On |
|---|---|---|
| 15 to 17 April 2005 | Warning (Mwera) | 16 April |
| 3 May 2015, 172 mm in a day | Watch (Kinyasini), 5 days late | 8 May |
| 17 April 2016 | none | |
| about 10 May 2017 | Watch (Mwera, Kisauni) | 9 May |
| 14 to 18 April 2018 | none | |
| 22 to 26 April 2020 | the highest level (Mwera), 5 days early | 17 April |

So it showed **2 of 6 on the right days**, 2 more about 5 days off, and missed 2. In the 40 months from December 2022 to
March 2026 it reached no level on Unguja, and Pemba reached Watch in two spells: 23 April 2023, and 28 to 29 October 2025. Whether those two were floods is not known. For Pemba no report with exact dates and places
was found, so nothing there has been checked.

For the flood-prone map, 13 neighbourhoods named in reports of the floods of 2005, 2015 and 2017 were looked up. 10 of
them have marked ground within 150 m of their name point; so does 53% of all built-up ground in and around Zanzibar Town. That is only
slightly better than chance: floods there come mostly from hollows and drains, which this map does not know.

The depth model was checked with the same 13 names. In a storm of 160 mm in 24 hours, 8 of the 13 have water 0.3 m or deeper
within 250 m of their name point; so does 39% of all built-up ground in and around the town. For water 1 m or deeper it is 4
of 13 and 13%. That is better than chance, but 13 places are too few to be sure. No measured depth or outline of
a flood on either island was found, so the depths themselves are unchecked.

One radar picture hints that modelled water stays too long, or is too much: on 1 May 2024, five days after the end of the April
replay, Sentinel-1 saw 0.4 km² of flood water on all of Unguja. Radar misses water under trees and between houses, and
there was no picture on the days of the rain, so this does not settle it.

The largest modelled ponds on Unguja lie beside the coral rock, for example 1.7 km² near 39.32 E, 5.93 S in the replay of April
2024. Rain may sink in there too, because the edge of the coral rock is approximate, so they are probably too large.

## What would help most

- Dates and places of floods from the Zanzibar Disaster Management Commission, above all for Pemba.
- Any river level or flow reading, for example at the Mwera.
- Names of the rivers, from people who live there.
- Terrain from the drone survey of the Zanzibar Mapping Initiative, which shows town hollows that 30 m terrain cannot.
