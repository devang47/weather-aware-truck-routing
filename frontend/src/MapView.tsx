import { useEffect, useMemo, useRef, useState } from "react";
import { GeoJSONSource, LngLatBounds, Map as MapLibre, Marker, NavigationControl, Popup, setWorkerUrl } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import type { Checkpoint, Plan, RouteOption } from "./api";
import { HEAT_LAYERS, RISK, bandLevel, distanceMi, hoursText, timeText, type HeatLayer } from "./format";

// MapLibre 6 loads its (self-contained) worker relative to its own module; once bundled, point it at Vite's copy.
setWorkerUrl(workerUrl);

const STYLE = "https://tiles.openfreemap.org/styles/positron";
const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
const riskColor = ["match", ["get", "risk"], 0, RISK[0].color, 1, RISK[1].color, 2, RISK[2].color, 3, RISK[3].color, RISK[4].color];

// Heatmap: every grid point gets weight w(level) for level 0..5 (band k spans [k, k+1)). The grid is regular
// and the kernel radius is 1.5 grid cells, so heatmap-intensity 1.6 makes the summed density ~= the weight
// of the local points. The colour stops then sit at each band's centre.
const weight = (level: number) => 0.06 + (0.94 * level) / 5;
const HEAT_COLOR = [
  "interpolate", ["linear"], ["heatmap-density"],
  0, "rgba(47,158,91,0)",
  0.05, "rgba(47,158,91,0.12)",
  weight(0.5), "rgba(47,158,91,0.36)",
  weight(1.5), "rgba(226,177,0,0.5)",
  weight(2.5), "rgba(240,123,29,0.58)",
  weight(3.5), "rgba(215,38,61,0.64)",
  weight(4.5), "rgba(107,47,160,0.7)",
];

export type Focus = { letter: string; index: number; nonce: number };

type Props = {
  plan: Plan | null;
  selected: string | null;
  onSelect: (letter: string) => void;
  focus: Focus | null;
};

export default function MapView({ plan, selected, onSelect, focus }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibre | null>(null);
  const markers = useRef<Marker[]>([]);
  const truckMarker = useRef<Marker | null>(null);
  const popup = useRef<Popup>(null!);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const planRef = useRef(plan);
  planRef.current = plan;

  const [ready, setReady] = useState(false);
  const [hour, setHour] = useState(0);
  const [layer, setLayer] = useState<HeatLayer>("risk");
  const [playing, setPlaying] = useState(false);

  const route = plan?.routes.find((r) => r.letter === selected) ?? null;

  // --- Map setup (once) ----------------------------------------------------------------------------
  useEffect(() => {
    const map = new MapLibre({
      container: container.current!,
      style: STYLE,
      center: [-96, 38.5],
      zoom: 3.6,
      attributionControl: { compact: true },
    });
    mapRef.current = map;
    popup.current = new Popup({ closeButton: true, maxWidth: "260px", offset: 10 });
    map.addControl(new NavigationControl({ showCompass: false }), "top-right");

    map.on("load", () => {
      const firstSymbol = map.getStyle().layers.find((l) => l.type === "symbol")?.id;
      for (const id of ["heat", "routes", "segments", "checkpoints"]) map.addSource(id, { type: "geojson", data: EMPTY });

      map.addLayer(
        {
          id: "heat",
          type: "heatmap",
          source: "heat",
          maxzoom: 12,
          paint: {
            "heatmap-color": HEAT_COLOR as never,
            "heatmap-intensity": 1.6,
            "heatmap-opacity": ["interpolate", ["linear"], ["zoom"], 8, 0.9, 11, 0.35],
          },
        },
        firstSymbol,
      );
      map.addLayer({
        id: "routes",
        type: "line",
        source: "routes",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#6b7a90", "line-width": 4, "line-opacity": 0.75 },
      });
      map.addLayer({
        id: "routes-selected-casing",
        type: "line",
        source: "routes",
        filter: ["==", ["get", "letter"], ""],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#ffffff", "line-width": 11 },
      });
      map.addLayer({
        id: "segments",
        type: "line",
        source: "segments",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": riskColor as never, "line-width": 6 },
      });
      map.addLayer({
        id: "routes-hit",
        type: "line",
        source: "routes",
        paint: { "line-color": "#000", "line-width": 16, "line-opacity": 0 },
      });
      map.addLayer({
        id: "checkpoints",
        type: "circle",
        source: "checkpoints",
        paint: {
          "circle-color": riskColor as never,
          "circle-radius": ["case", ["get", "selected"], 5.5, 3],
          "circle-stroke-color": "#fff",
          "circle-stroke-width": ["case", ["get", "selected"], 1.5, 1],
          "circle-opacity": ["case", ["get", "selected"], 1, 0.75],
        },
      });

      for (const id of ["routes-hit", "checkpoints"]) {
        map.on("mouseenter", id, () => (map.getCanvas().style.cursor = "pointer"));
        map.on("mouseleave", id, () => (map.getCanvas().style.cursor = ""));
      }
      map.on("click", "routes-hit", (e) => {
        if (map.queryRenderedFeatures(e.point, { layers: ["checkpoints"] }).length) return;
        const letter = e.features?.[0]?.properties?.letter;
        if (letter) onSelectRef.current(letter);
      });
      map.on("click", "checkpoints", (e) => {
        const props = e.features?.[0]?.properties;
        const r = planRef.current?.routes.find((x) => x.letter === props?.letter);
        if (!r || props == null) return;
        onSelectRef.current(r.letter);
        showCheckpoint(map, popup.current, r, r.checkpoints[props.index]);
      });
      setReady(true);
    });
    return () => map.remove();
  }, []);

  // --- New plan: routes, markers, fit --------------------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    markers.current.forEach((m) => m.remove());
    markers.current = [];
    popup.current.remove();
    setHour(0);
    setPlaying(false);
    if (!plan) {
      (map.getSource("routes") as GeoJSONSource).setData(EMPTY);
      return;
    }
    (map.getSource("routes") as GeoJSONSource).setData({
      type: "FeatureCollection",
      features: plan.routes.map((r) => ({
        type: "Feature",
        properties: { letter: r.letter },
        geometry: { type: "LineString", coordinates: r.coords },
      })),
    });

    const bounds = new LngLatBounds();
    plan.routes.forEach((r) => r.coords.forEach((c) => bounds.extend(c)));
    const narrow = window.innerWidth < 760;
    map.fitBounds(bounds, { padding: { top: 60, left: 50, right: 60, bottom: narrow ? 150 : 190 }, duration: 900 });

    markers.current.push(
      new Marker({ color: "#123b4a" }).setLngLat([plan.origin.lon, plan.origin.lat]).addTo(map),
      new Marker({ color: "#f07b1d" }).setLngLat([plan.destination.lon, plan.destination.lat]).addTo(map),
    );
    plan.routes.forEach((r, i) => {
      const el = document.createElement("button");
      el.className = "route-chip";
      el.dataset.letter = r.letter;
      el.innerHTML = `<b>${r.letter}</b> ${hoursText(r.duration_h)}${r.letter === plan.recommended ? " <i>★</i>" : ""}`;
      el.setAttribute("aria-label", `Select route ${r.letter}`);
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        onSelectRef.current(r.letter);
      });
      const at = r.coords[Math.floor(r.coords.length * [0.5, 0.36, 0.64][i % 3])];
      markers.current.push(new Marker({ element: el }).setLngLat(at).addTo(map));
    });
  }, [plan, ready]);

  // --- Selection: highlight route, risk-coloured segments, checkpoint emphasis ---------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    map.setFilter("routes-selected-casing", ["==", ["get", "letter"], selected ?? ""]);
    (map.getSource("segments") as GeoJSONSource).setData(route ? riskSegments(route) : EMPTY);
    (map.getSource("checkpoints") as GeoJSONSource).setData({
      type: "FeatureCollection",
      // Selected route last so its checkpoints draw on top.
      features: [...(plan?.routes ?? []).filter((r) => r.letter !== selected), ...(route ? [route] : [])].flatMap((r) =>
          r.checkpoints.map((cp, index) => ({
            type: "Feature" as const,
            properties: { letter: r.letter, index, risk: cp.risk, selected: r.letter === selected },
            geometry: { type: "Point" as const, coordinates: [cp.lon, cp.lat] },
          })),
        ),
    });
    document.querySelectorAll<HTMLElement>(".route-chip").forEach((el) => {
      el.classList.toggle("selected", el.dataset.letter === selected);
    });
  }, [plan, route, selected, ready]);

  // --- Focus a checkpoint picked from the table ----------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    const r = plan?.routes.find((x) => x.letter === focus?.letter);
    if (!map || !focus || !r) return;
    const cp = r.checkpoints[focus.index];
    map.flyTo({ center: [cp.lon, cp.lat], zoom: Math.max(map.getZoom(), 7), duration: 700 });
    showCheckpoint(map, popup.current, r, cp);
  }, [focus, plan]);

  // --- Heatmap data: rebuilt only when the plan or the variable changes ----------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const source = map.getSource("heat") as GeoJSONSource;
    if (!plan) return void source.setData(EMPTY);
    const h = plan.heatmap;
    const { bands } = HEAT_LAYERS[layer];
    source.setData({
      type: "FeatureCollection",
      features: h.points.map((p, i) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: p },
        properties: Object.fromEntries(h[layer][i].map((v, t) => [`h${t}`, weight(bandLevel(v, bands, layer === "risk"))])),
      })),
    });
    // Kernel radius = 1.5 grid cells, converted to screen pixels at each zoom (512 px world at z0).
    const lat = h.points.reduce((s, p) => s + p[1], 0) / Math.max(1, h.points.length);
    const r0 = (1.5 * h.spacing_deg * 512) / 360 / Math.cos((lat * Math.PI) / 180);
    map.setPaintProperty("heat", "heatmap-radius", ["interpolate", ["exponential", 2], ["zoom"], 0, r0, 12, r0 * 4096]);
  }, [plan, layer, ready]);

  // --- Slider: only a paint property changes, so scrubbing never re-uploads data -------------------
  useEffect(() => {
    if (ready) mapRef.current?.setPaintProperty("heat", "heatmap-weight", ["get", `h${hour}`]);
  }, [hour, ready, plan, layer]);

  useEffect(() => {
    if (!playing || !plan) return;
    const id = setInterval(() => setHour((h) => (h + 1) % plan.heatmap.hours), 550);
    return () => clearInterval(id);
  }, [playing, plan]);

  // --- Truck position at the slider time ---------------------------------------------------------
  const routeMiles = useMemo(() => {
    if (!route) return [];
    const out = [0];
    for (let i = 1; i < route.coords.length; i++) out.push(out[i - 1] + distanceMi(route.coords[i - 1], route.coords[i]));
    return out;
  }, [route]);

  const slotTime = plan ? new Date(Date.parse(plan.heatmap.start) + hour * 3600_000) : null;
  const truck = plan && route && slotTime ? truckAt(route, routeMiles, (slotTime.getTime() - Date.parse(plan.departure)) / 1000) : null;

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !truck) return void truckMarker.current?.remove();
    if (!truckMarker.current) {
      const el = document.createElement("div");
      el.className = "truck";
      el.title = "Truck position at the selected forecast hour";
      truckMarker.current = new Marker({ element: el });
    }
    truckMarker.current.setLngLat(truck.coord).addTo(map);
  }, [truck?.coord[0], truck?.coord[1]]);

  return (
    <div className="map-wrap">
      <div ref={container} className="map" />
      {plan && (
      <section className="timeline" aria-label="Forecast timeline">
        <div className="timeline-row">
          <button className="play" onClick={() => setPlaying((p) => !p)} aria-label={playing ? "Pause" : "Play forecast"}>
            {playing ? "❚❚" : "▶"}
          </button>
          <input
            type="range"
            min={0}
            max={plan.heatmap.hours - 1}
            value={hour}
            onChange={(e) => {
              setPlaying(false);
              setHour(Number(e.target.value));
            }}
            aria-label="Forecast hour"
          />
          <div className="slot">
            <strong>{slotTime && timeText(slotTime)}</strong>
            <span>+{hour}h</span>
          </div>
        </div>
        <div className="timeline-row secondary">
          <div className="seg" role="radiogroup" aria-label="Heatmap variable">
            {(Object.keys(HEAT_LAYERS) as HeatLayer[]).map((k) => (
              <button key={k} role="radio" aria-checked={layer === k} className={layer === k ? "on" : ""} onClick={() => setLayer(k)}>
                {HEAT_LAYERS[k].label}
              </button>
            ))}
          </div>
          {truck && route && (
            <span className="truck-status">
              <i className="truck-dot" /> Route {route.letter}: {truck.status}
            </span>
          )}
        </div>
        <ol className="legend">
          {HEAT_LAYERS[layer].legend.map((label, k) => (
            <li key={label}>
              <i style={{ background: RISK[k].color }} />
              {label}
            </li>
          ))}
        </ol>
      </section>
      )}
    </div>
  );
}

function showCheckpoint(map: MapLibre, popup: Popup, route: RouteOption, cp: Checkpoint) {
  const risk = RISK[cp.risk];
  popup
    .setLngLat([cp.lon, cp.lat])
    .setHTML(
      `<div class="pop">
        <div class="pop-title">Route ${route.letter} · mile ${Math.round(cp.mile)}</div>
        <div class="pop-eta">ETA ${timeText(cp.eta)}</div>
        <dl>
          <dt>Wind</dt><dd>${Math.round(cp.wind)} mph <small>(gust ${Math.round(cp.gust)})</small></dd>
          <dt>Rain</dt><dd>${cp.rain.toFixed(2)} in/hr</dd>
          <dt>Snow</dt><dd>${cp.snow.toFixed(2)} in/hr</dd>
        </dl>
        <span class="risk-pill" style="--c:${risk.color}">${risk.label}</span>
        ${cp.factor ? `<small class="pop-factor">driven by ${cp.factor}</small>` : ""}
      </div>`,
    )
    .addTo(map);
}

/** Split the route into runs coloured by the risk of the checkpoint that covers them. */
function riskSegments(route: RouteOption): GeoJSON.FeatureCollection {
  const cps = route.checkpoints;
  const features: GeoJSON.Feature[] = [];
  let k = 0;
  let line: [number, number][] = [route.coords[0]];
  let mi = 0;
  const flush = (risk: number) => {
    features.push({ type: "Feature", properties: { risk }, geometry: { type: "LineString", coordinates: line } });
    line = [line[line.length - 1]];
  };
  for (let i = 1; i < route.coords.length; i++) {
    mi += distanceMi(route.coords[i - 1], route.coords[i]);
    line.push(route.coords[i]);
    while (k < cps.length - 1 && mi >= (cps[k].mile + cps[k + 1].mile) / 2) {
      if (cps[k + 1].risk !== cps[k].risk) flush(cps[k].risk);
      k++;
    }
  }
  flush(cps[k].risk);
  return { type: "FeatureCollection", features };
}

function truckAt(route: RouteOption, cum: number[], elapsed: number) {
  const { coords, times } = route;
  const last = coords.length - 1;
  if (elapsed <= 0) return { coord: coords[0], status: `departs in ${hoursText(-elapsed / 3600)}` };
  if (elapsed >= times[last]) return { coord: coords[last], status: "arrived" };
  let lo = 0;
  let hi = last;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (times[mid] <= elapsed) lo = mid;
    else hi = mid;
  }
  const f = (elapsed - times[lo]) / (times[hi] - times[lo] || 1);
  const coord: [number, number] = [
    coords[lo][0] + (coords[hi][0] - coords[lo][0]) * f,
    coords[lo][1] + (coords[hi][1] - coords[lo][1]) * f,
  ];
  const mile = Math.round(cum[lo] + (cum[hi] - cum[lo]) * f);
  // Far more time than the distance needs (at 65 mph) means an hours-of-service rest stop on this stretch.
  const resting = times[hi] - times[lo] - ((cum[hi] - cum[lo]) / 65) * 3600 > 20 * 60;
  return { coord, status: `${resting ? "resting (HOS break)" : "driving"} · mile ${mile}` };
}
