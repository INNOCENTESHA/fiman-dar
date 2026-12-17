// Run with: node --experimental-strip-types --test supabase/functions/ussd/menu.test.ts
// (or: deno test supabase/functions/ussd/)
import assert from "node:assert/strict";
import { test } from "node:test";
import { step } from "./menu.ts";

test("main menu", () => {
  const s = step("");
  assert.ok(s.reply.startsWith("CON FIMAN"));
  assert.equal(s.action, undefined);
});

test("subscribe flow", () => {
  assert.ok(step("1").reply.includes("1. Jangwani"));
  const s = step("1*2");
  assert.ok(s.reply.startsWith("END Umesajiliwa"));
  assert.deepEqual(s.action?.kind, "subscribe");
  assert.equal(s.action?.kind === "subscribe" && s.action.area.name, "Kigogo");
});

test("report flow", () => {
  assert.ok(step("2*1").reply.startsWith("CON Maji yana kina gani?"));
  const s = step("2*1*2");
  assert.deepEqual(s.action, {
    kind: "report", depth_cm: 50,
    area: { name: "Jangwani", zone_id: "msimbazi_lower", lon: 39.2655, lat: -6.8125 },
  });
});

test("unsubscribe", () => {
  assert.deepEqual(step("3").action, { kind: "unsubscribe" });
});

test("invalid choices end the session without an action", () => {
  for (const input of ["9", "1*0", "1*x", "2*6", "2*1*4"]) {
    const s = step(input);
    assert.ok(s.reply.startsWith("END Chaguo si sahihi"), input);
    assert.equal(s.action, undefined, input);
  }
});

test("every reply fits a USSD screen", () => {
  for (const input of ["", "1", "2", "2*1", "1*1", "2*1*1", "3"]) {
    assert.ok(step(input).reply.length <= 182, input);
  }
});
