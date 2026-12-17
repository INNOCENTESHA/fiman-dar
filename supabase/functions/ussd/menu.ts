// USSD menu logic for Africa's Talking, kept free of I/O so it can be tested.
//
// Africa's Talking sends the whole input so far as `text`, joined by "*", e.g. "1*2".
// We answer with "CON ..." to keep the session open or "END ..." to close it.

export interface Area {
  name: string;
  zone_id: string;
  lon: number;
  lat: number;
}

// Must match config/aoi/msimbazi.yaml hotspots and config/alerts/thresholds.yaml zones.
export const AREAS: Area[] = [
  { name: "Jangwani", zone_id: "msimbazi_lower", lon: 39.2655, lat: -6.8125 },
  { name: "Kigogo", zone_id: "msimbazi_lower", lon: 39.247, lat: -6.824 },
  { name: "Mkwajuni", zone_id: "msimbazi_lower", lon: 39.27, lat: -6.806 },
  { name: "Tabata Relini", zone_id: "msimbazi_lower", lon: 39.228, lat: -6.833 },
  { name: "Vingunguti", zone_id: "msimbazi_lower", lon: 39.229, lat: -6.852 },
];

export const DEPTHS: { label: string; cm: number }[] = [
  { label: "Kifundoni (chini ya 20cm)", cm: 15 },
  { label: "Magotini (karibu 50cm)", cm: 50 },
  { label: "Kiunoni au zaidi (1m+)", cm: 100 },
];

export type Action =
  | { kind: "subscribe"; area: Area }
  | { kind: "unsubscribe" }
  | { kind: "report"; area: Area; depth_cm: number };

export interface Step {
  reply: string;
  action?: Action;
}

const areaMenu = (title: string) =>
  `CON ${title}\n` + AREAS.map((a, i) => `${i + 1}. ${a.name}`).join("\n");

function pick<T>(list: T[], choice: string | undefined): T | undefined {
  const n = Number(choice);
  return Number.isInteger(n) && n >= 1 && n <= list.length ? list[n - 1] : undefined;
}

export function step(text: string): Step {
  const parts = text === "" ? [] : text.split("*");
  const [top, second, third] = parts;

  if (parts.length === 0) {
    return {
      reply:
        "CON FIMAN: Tahadhari za Mafuriko Dar es Salaam\n" +
        "1. Jiandikishe kupata tahadhari kwa SMS\n" +
        "2. Ripoti mafuriko\n" +
        "3. Jiondoe kwenye tahadhari",
    };
  }
  if (top === "1") {
    if (parts.length === 1) return { reply: areaMenu("Chagua eneo lako:") };
    const area = pick(AREAS, second);
    if (!area) return { reply: "END Chaguo si sahihi. Tafadhali jaribu tena." };
    return {
      reply: `END Umesajiliwa kupata tahadhari za mafuriko kwa ${area.name}. ` +
        "Kujiondoa, piga tena na uchague 3. Huduma ni bure.",
      action: { kind: "subscribe", area },
    };
  }
  if (top === "2") {
    if (parts.length === 1) return { reply: areaMenu("Mafuriko yako wapi?") };
    const area = pick(AREAS, second);
    if (!area) return { reply: "END Chaguo si sahihi. Tafadhali jaribu tena." };
    if (parts.length === 2) {
      return {
        reply: "CON Maji yana kina gani?\n" + DEPTHS.map((d, i) => `${i + 1}. ${d.label}`).join("\n"),
      };
    }
    const depth = pick(DEPTHS, third);
    if (!depth) return { reply: "END Chaguo si sahihi. Tafadhali jaribu tena." };
    return {
      reply: "END Asante kwa taarifa. Kaa mbali na maji yanayotiririka na fuata maelekezo ya viongozi.",
      action: { kind: "report", area, depth_cm: depth.cm },
    };
  }
  if (top === "3") {
    return { reply: "END Umejiondoa. Hutapokea tahadhari tena.", action: { kind: "unsubscribe" } };
  }
  return { reply: "END Chaguo si sahihi. Tafadhali jaribu tena." };
}
