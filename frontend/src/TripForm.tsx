import { useEffect, useState, type FormEvent } from "react";
import { suggestPlaces, type Place, type PlanRequest } from "./api";
import { toLocalInput } from "./format";

type PlaceValue = { text: string; place?: Place };

const PRESETS: { origin: Place; destination: Place }[] = [
  {
    origin: { label: "Chicago, Illinois, US", lat: 41.8781, lon: -87.6298 },
    destination: { label: "Denver, Colorado, US", lat: 39.7392, lon: -104.9903 },
  },
  {
    origin: { label: "Denver, Colorado, US", lat: 39.7392, lon: -104.9903 },
    destination: { label: "Salt Lake City, Utah, US", lat: 40.7608, lon: -111.891 },
  },
  {
    origin: { label: "Dallas, Texas, US", lat: 32.7767, lon: -96.797 },
    destination: { label: "Atlanta, Georgia, US", lat: 33.749, lon: -84.388 },
  },
];

const city = (p: Place) => p.label.split(",")[0];

function PlaceField({ id, label, value, onChange }: { id: string; label: string; value: PlaceValue; onChange: (v: PlaceValue) => void }) {
  const [options, setOptions] = useState<Place[]>([]);
  const text = value.text.trim();

  useEffect(() => {
    if (text.length < 3 || value.place) return;
    const ctl = new AbortController();
    const timer = setTimeout(() => suggestPlaces(text, ctl.signal).then(setOptions).catch(() => {}), 250);
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [text, value.place]);

  return (
    <label className="field">
      <span>{label}</span>
      <input
        id={id}
        list={`${id}-options`}
        value={value.text}
        autoComplete="off"
        placeholder="City, address or place"
        required
        onChange={(e) => onChange({ text: e.target.value, place: options.find((o) => o.label === e.target.value) })}
      />
      <datalist id={`${id}-options`}>
        {options.map((o) => (
          <option key={`${o.label}${o.lat}`} value={o.label} />
        ))}
      </datalist>
    </label>
  );
}

export default function TripForm({ loading, onSubmit }: { loading: boolean; onSubmit: (req: PlanRequest) => void }) {
  const [origin, setOrigin] = useState<PlaceValue>({ text: PRESETS[0].origin.label, place: PRESETS[0].origin });
  const [destination, setDestination] = useState<PlaceValue>({ text: PRESETS[0].destination.label, place: PRESETS[0].destination });
  const [departure, setDeparture] = useState(() => {
    const d = new Date(Date.now() + 30 * 60_000);
    d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0);
    return toLocalInput(d);
  });
  const [load, setLoad] = useState("38000");
  const [spacing, setSpacing] = useState<10 | 25 | 50>(25);
  const [hos, setHos] = useState(true);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit({
      origin: origin.place ?? origin.text,
      destination: destination.place ?? destination.text,
      departure: new Date(departure).toISOString(),
      load_lb: Number(load),
      interval_mi: spacing,
      hos,
    });
  };

  return (
    <form className="trip-form" onSubmit={submit}>
      <div className="presets" aria-label="Example trips">
        {PRESETS.map((p) => (
          <button
            key={p.origin.label + p.destination.label}
            type="button"
            onClick={() => {
              setOrigin({ text: p.origin.label, place: p.origin });
              setDestination({ text: p.destination.label, place: p.destination });
            }}
          >
            {city(p.origin)} → {city(p.destination)}
          </button>
        ))}
      </div>
      <PlaceField id="origin" label="Origin" value={origin} onChange={setOrigin} />
      <PlaceField id="destination" label="Destination" value={destination} onChange={setDestination} />
      <div className="row">
        <label className="field">
          <span>Departure</span>
          <input
            type="datetime-local"
            value={departure}
            min={toLocalInput(new Date())}
            max={toLocalInput(new Date(Date.now() + 7 * 86_400_000))}
            onChange={(e) => setDeparture(e.target.value)}
            required
          />
        </label>
        <label className="field">
          <span>Load weight (lb)</span>
          <input type="number" inputMode="numeric" min={0} max={80000} step={500} value={load} onChange={(e) => setLoad(e.target.value)} required />
        </label>
      </div>
      <div className="row align-end">
        <fieldset className="field">
          <legend>Weather checkpoint every</legend>
          <div className="seg">
            {([10, 25, 50] as const).map((n) => (
              <button key={n} type="button" className={spacing === n ? "on" : ""} aria-pressed={spacing === n} onClick={() => setSpacing(n)}>
                {n} mi
              </button>
            ))}
          </div>
        </fieldset>
        <label className="check" title="30 min break after 8 h of driving, 10 h off duty after 11 h">
          <input type="checkbox" checked={hos} onChange={(e) => setHos(e.target.checked)} />
          HOS rest breaks
        </label>
      </div>
      <button className="primary" disabled={loading}>
        {loading ? "Routing & sampling weather…" : "Plan routes"}
      </button>
    </form>
  );
}
