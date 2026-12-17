export const RISK = [
  { label: "Low", color: "#2f9e5b" },
  { label: "Moderate", color: "#e2b100" },
  { label: "High", color: "#f07b1d" },
  { label: "Severe", color: "#d7263d" },
  { label: "No Travel", color: "#6b2fa0" },
] as const;

export type HeatLayer = "risk" | "wind" | "rain" | "snow";

/** Lower bound of each risk band (Low, Moderate, High, Severe, No Travel), from the spec tables. */
export const HEAT_LAYERS: Record<HeatLayer, { label: string; bands: number[]; legend: string[] }> = {
  risk: { label: "Risk", bands: [0, 1, 2, 3, 4], legend: RISK.map((r) => r.label) },
  wind: { label: "Wind", bands: [0, 25, 35, 45, 55], legend: ["<25", "25–34", "35–44", "45–54", "≥55 mph"] },
  rain: { label: "Rain", bands: [0, 0.1, 0.25, 0.5, 1.0], legend: ["<0.10", "0.10–0.25", "0.25–0.50", "0.50–1.00", ">1.00 in/hr"] },
  snow: { label: "Snow", bands: [0, 0.5, 1, 2, 3], legend: ["<0.5", "0.5–1.0", "1.0–2.0", "2.0–3.0", ">3.0 in/hr"] },
};

/** Map a value onto a continuous 0..5 scale where band k spans [k, k+1). Risk levels land mid-band. */
export function bandLevel(value: number, bands: number[], discrete: boolean): number {
  if (discrete) return value + 0.5;
  for (let k = 4; k >= 0; k--) {
    if (value >= bands[k]) {
      const width = k < 4 ? bands[k + 1] - bands[k] : bands[4] - bands[3];
      return k + Math.min(0.999, (value - bands[k]) / width);
    }
  }
  return 0;
}

export function hoursText(h: number): string {
  const total = Math.round(h * 60);
  return `${Math.floor(total / 60)}h ${String(total % 60).padStart(2, "0")}m`;
}

const timeFmt = new Intl.DateTimeFormat(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
export const timeText = (iso: string | Date) => timeFmt.format(new Date(iso));

export const miles = (m: number) => `${Math.round(m).toLocaleString()} mi`;

export function distanceMi([lon1, lat1]: [number, number], [lon2, lat2]: [number, number]): number {
  const r = Math.PI / 180;
  const h = Math.sin(((lat2 - lat1) * r) / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(((lon2 - lon1) * r) / 2) ** 2;
  return 2 * 3958.8 * Math.asin(Math.sqrt(h));
}

/** Local value for an <input type="datetime-local">. */
export function toLocalInput(d: Date): string {
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}
