export type Place = { label: string; lat: number; lon: number };

export type Checkpoint = {
  mile: number;
  lat: number;
  lon: number;
  span_mi: number;
  eta: string;
  wind: number;
  gust: number;
  rain: number;
  snow: number;
  risk: number;
  factor: "wind" | "rain" | "snow" | null;
};

export type RouteOption = {
  letter: string;
  name: string;
  distance_mi: number;
  drive_h: number;
  duration_h: number;
  arrival: string;
  coords: [number, number][]; // [lon, lat]
  times: number[]; // wall-clock seconds after departure, per coord
  checkpoints: Checkpoint[];
  risk_miles: number[]; // indexed by risk level
  avg_risk: number;
  max_risk: number;
};

export type Heatmap = {
  start: string;
  hours: number;
  spacing_deg: number;
  points: [number, number][];
  risk: number[][];
  wind: number[][];
  rain: number[][];
  snow: number[][];
};

export type Plan = {
  departure: string;
  load_lb: number;
  interval_mi: number;
  hos: boolean;
  origin: Place;
  destination: Place;
  engine: "valhalla" | "osrm";
  weather_grid_deg: number;
  routes: RouteOption[];
  recommended: string;
  reason: string;
  warnings: string[];
  heatmap: Heatmap;
};

export type PlanRequest = {
  origin: Place | string;
  destination: Place | string;
  departure: string;
  load_lb: number;
  interval_mi: 10 | 25 | 50;
  hos: boolean;
};

async function json<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error ?? `Request failed (${res.status})`);
  return body as T;
}

export async function fetchPlan(req: PlanRequest, signal?: AbortSignal): Promise<Plan> {
  const res = await fetch("/api/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
    signal,
  });
  return json<Plan>(res);
}

export async function suggestPlaces(q: string, signal: AbortSignal): Promise<Place[]> {
  const res = await fetch(`/api/geocode?q=${encodeURIComponent(q)}`, { signal });
  return (await json<{ results: Place[] }>(res)).results;
}
