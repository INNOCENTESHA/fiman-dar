# My location

The button **Eneo langu / My location** on the map shows what FIMAN knows about one spot. The browser asks the visitor
for permission first. Without permission, or when the device only knows the position to more than 1 km, the visitor
touches the map instead. **Choose a place on the map** does the same for any other place.

## What it shows

| Line | From | Looked up |
|---|---|---|
| Flood risk in general | [flood-prone areas](flood-prone.md) | the highest risk within 100 m, or within the accuracy of the position if that is larger |
| Water depth forecast | the deepest water of the current [model run](flood-player.md), from 0.3 m | the same distance |
| River | live flow and level of the catchment around the spot | the inner catchment where two overlap |
| Rain | last 24 hours, and the wettest 24 hours of the next 3 days | the sub-catchment around the spot |

Where a map or model does not reach, the page says so. No mark never means "safe", and the page says that too.
During the replay of a past flood only the first line is shown.
A position on another view (mainland, Unguja, Pemba) gets a link to that view, which looks the position up again.

## Privacy

`web/place.js` looks everything up in the visitor's own browser, in files that are the same for everyone. The position
is not stored, not put in the page address and not sent to FIMAN. As on any web map, the background map pictures of the
part being looked at are loaded from OpenStreetMap.

## Limits

These are the limits of the maps behind it: cells of 30 to 100 m, no drains, and little checking outside the Msimbazi.
