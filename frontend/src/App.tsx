import { useRef, useState } from "react";
import { fetchPlan, type Plan, type PlanRequest } from "./api";
import MapView, { type Focus } from "./MapView";
import RouteResults from "./RouteResults";
import TripForm from "./TripForm";
import { RISK } from "./format";

export default function App() {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [focus, setFocus] = useState<Focus | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inflight = useRef<AbortController | null>(null);

  const submit = async (req: PlanRequest) => {
    inflight.current?.abort();
    const ctl = (inflight.current = new AbortController());
    setLoading(true);
    setError(null);
    try {
      const result = await fetchPlan(req, ctl.signal);
      setPlan(result);
      setSelected(result.recommended);
      setFocus(null);
    } catch (e) {
      if (!ctl.signal.aborted) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (inflight.current === ctl) setLoading(false);
    }
  };

  return (
    <div className="app">
      <aside className="panel">
        <header className="brand">
          <h1>Weather-Aware Truck Routing</h1>
          <p>Three route options, scored by the forecast at the time your truck reaches each checkpoint.</p>
        </header>
        <TripForm loading={loading} onSubmit={submit} />
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {plan ? (
          <RouteResults plan={plan} selected={selected} onSelect={setSelected} onFocus={(letter, index) => setFocus({ letter, index, nonce: Date.now() })} />
        ) : (
          !loading && (
            <div className="empty">
              <p>Risk levels used throughout:</p>
              <ol className="legend">
                {RISK.map((r) => (
                  <li key={r.label}>
                    <i style={{ background: r.color }} />
                    {r.label}
                  </li>
                ))}
              </ol>
            </div>
          )
        )}
      </aside>
      <main className={`main${loading ? " loading" : ""}`}>
        <MapView plan={plan} selected={selected} onSelect={setSelected} focus={focus} />
      </main>
    </div>
  );
}
