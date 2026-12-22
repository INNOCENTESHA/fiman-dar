// Checks the sources the public map reads directly from the visitor's browser: that they answer,
// allow other sites to read them, and give the live model what it needs.
//     node scripts/check_live.mjs [folder for satellite pictures]
import { createRequire } from "node:module";
import { readFileSync, mkdirSync, writeFileSync } from "node:fs";

const root = new URL("..", import.meta.url).pathname;
const L = createRequire(import.meta.url)(`${root}web/live.js`);
const { catchments } = JSON.parse(readFileSync(`${root}web/data/catchments/catchments.json`, "utf8"));
const out = process.argv[2];
if (out) mkdirSync(out, { recursive: true });
let bad = 0;

async function get(name, url) {
  const r = await fetch(url, { headers: { Origin: "https://example.org" } });
  const cors = r.headers.get("access-control-allow-origin");
  console.log(`${name}: ${r.status}, readable from other sites: ${cors || "no"}, ${r.headers.get("content-type")}`);
  if (!r.ok) throw new Error(`${name}: ${r.status} ${(await r.text()).slice(0, 300)}`);
  return { r, cors };
}
function show(res) {
  console.log(`  event: ${res.event.kind} ${res.event.level || ""} ${res.event.places.map((p) => p.name).join(", ")}`);
  for (const c of res.catchments) {
    console.log(`  ${c.name}: ${c.last_24h_mm.toFixed(1)} mm in 24 h, now ${c.now_m3s.toFixed(1)} m3/s, ` +
      `peak ${c.peak_m3s.toFixed(1)} at ${c.peak_time_utc} UTC (${c.model}), level ${c.level || "none"}`);
  }
}
const events = { "Live": null, "April 2024 floods": Date.UTC(2024, 3, 23, 18), "Cyclone Hidaya": Date.UTC(2024, 4, 4, 15) };
for (const [name, past] of Object.entries(events)) {
  try {
    const { r, cors } = await get(`${name} rain`, L.rainUrl(catchments, past));
    if (!cors) throw new Error("the browser would not be allowed to read this");
    show(L.parse(catchments, await r.json(), past || Date.now()));
  } catch (e) { bad++; console.error(`FAILED ${name}: ${e.message}`); }
}

const wms = "https://view.eumetsat.int/geoserver/wms?service=WMS&version=1.1.1&request=GetMap&layers=msg_iodc:h63" +
  "&styles=&srs=EPSG:4326&format=image/png&transparent=true";
const shots = { latest: "&bbox=20,-20,50,10&width=600&height=600",
  hidaya: "&bbox=20,-20,50,10&width=600&height=600&time=2024-05-04T12:00:00.000Z",
  hidaya_dar: "&bbox=38.6,-7.4,39.8,-6.2&width=400&height=400&time=2024-05-04T12:00:00.000Z" };
for (const [name, q] of Object.entries(shots)) {
  try {
    const { r } = await get(`satellite rain ${name}`, wms + q);
    if (out) writeFileSync(`${out}/${name}.png`, Buffer.from(await r.arrayBuffer()));
  } catch (e) { bad++; console.error(`FAILED satellite rain ${name}: ${e.message}`); }
}
try {
  const { r } = await get("satellite times", "https://view.eumetsat.int/geoserver/msg_iodc/h63/ows?service=WMS&request=GetCapabilities&version=1.3.0");
  console.log("  " + ((await r.text()).match(/<Dimension name="time"[^>]*>([^<]*)/) || [])[0]);
  const legend = await get("satellite legend", "https://view.eumetsat.int/geoserver/wms?service=WMS&version=1.1.1&request=GetLegendGraphic&layer=msg_iodc:h63&format=image/png");
  if (out) writeFileSync(`${out}/legend.png`, Buffer.from(await legend.r.arrayBuffer()));
} catch (e) { console.error(e.message); }
process.exit(bad ? 1 : 0);
