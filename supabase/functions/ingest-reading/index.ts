// Supabase Edge Function: receives readings from water level and rain gauges.
//
// Sensors (or their GSM / LoRaWAN gateway) POST JSON to
//   https://<project>.supabase.co/functions/v1/ingest-reading
// with header  x-sensor-token: <the sensor's secret token>
// and body     {"sensor_id": "msimbazi-jangwani-wl1", "value": 1.82,
//               "observed_at": "2026-04-20T06:00:00Z", "battery_v": 3.9}
// A batch can be sent as {"readings": [ ... ]} for one sensor.
//
// Deploy from the Supabase dashboard or Codespaces: supabase functions deploy ingest-reading --no-verify-jwt
import { createClient } from "npm:@supabase/supabase-js@2";

const supabase = createClient(
  Deno.env.get("SUPABASE_URL")!,
  Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
);

async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return json({ error: "POST only" }, 405);
  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch {
    return json({ error: "invalid JSON" }, 400);
  }
  const rows = (Array.isArray(body.readings) ? body.readings : [body]) as Record<string, unknown>[];
  const sensorId = String(rows[0]?.sensor_id ?? body.sensor_id ?? "");
  const token = req.headers.get("x-sensor-token") ?? "";
  if (!sensorId || !token) return json({ error: "sensor_id and x-sensor-token required" }, 401);

  const { data: sensor, error } = await supabase
    .from("sensors").select("id, token_sha256, active").eq("id", sensorId).maybeSingle();
  if (error) return json({ error: "lookup failed" }, 500);
  if (!sensor || !sensor.active || sensor.token_sha256 !== (await sha256(token))) {
    return json({ error: "unknown sensor or bad token" }, 403);
  }

  const now = new Date().toISOString();
  const readings = [];
  for (const r of rows) {
    const value = Number(r.value);
    if (!Number.isFinite(value) || (r.sensor_id && r.sensor_id !== sensorId)) {
      return json({ error: "each reading needs a numeric value for this sensor" }, 422);
    }
    readings.push({
      sensor_id: sensorId,
      observed_at: typeof r.observed_at === "string" ? r.observed_at : now,
      value,
      battery_v: r.battery_v == null ? null : Number(r.battery_v),
    });
  }
  const { error: insertError } = await supabase
    .from("readings").upsert(readings, { onConflict: "sensor_id,observed_at" });
  if (insertError) return json({ error: insertError.message }, 400);
  return json({ stored: readings.length });
});
