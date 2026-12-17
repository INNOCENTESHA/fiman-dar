// Supabase Edge Function: USSD callback for Africa's Talking.
//
// In the Africa's Talking dashboard, create a USSD service code and set its callback URL to
//   https://<project>.supabase.co/functions/v1/ussd?key=<USSD_CALLBACK_KEY>
// Deploy with: supabase functions deploy ussd --no-verify-jwt
// and set the secret USSD_CALLBACK_KEY to a long random value.
import { createClient } from "npm:@supabase/supabase-js@2";
import { step } from "./menu.ts";

const supabase = createClient(
  Deno.env.get("SUPABASE_URL")!,
  Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
);
const CALLBACK_KEY = Deno.env.get("USSD_CALLBACK_KEY") ?? "";

const text = (body: string, status = 200) =>
  new Response(body, { status, headers: { "content-type": "text/plain; charset=utf-8" } });

Deno.serve(async (req) => {
  if (req.method !== "POST") return text("POST only", 405);
  if (!CALLBACK_KEY || new URL(req.url).searchParams.get("key") !== CALLBACK_KEY) {
    return text("forbidden", 403);
  }
  const form = await req.formData();
  const phone = String(form.get("phoneNumber") ?? "");
  const { reply, action } = step(String(form.get("text") ?? ""));

  try {
    if (action?.kind === "subscribe") {
      const { error } = await supabase.from("subscribers").upsert({
        phone, zone_id: action.area.zone_id, area: action.area.name,
        channel: "ussd", active: true, updated_at: new Date().toISOString(),
      }, { onConflict: "phone" });
      if (error) throw error;
    } else if (action?.kind === "unsubscribe") {
      const { error } = await supabase.from("subscribers")
        .update({ active: false, updated_at: new Date().toISOString() }).eq("phone", phone);
      if (error) throw error;
    } else if (action?.kind === "report") {
      const { error } = await supabase.from("community_reports").insert({
        channel: "ussd", depth_cm: action.depth_cm, note: action.area.name,
        location: `SRID=4326;POINT(${action.area.lon} ${action.area.lat})`,
      });
      if (error) throw error;
    }
  } catch (err) {
    console.error(err);
    return text("END Samahani, kuna tatizo. Tafadhali jaribu tena baadaye.");
  }
  return text(reply);
});
