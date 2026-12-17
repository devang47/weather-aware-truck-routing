import type { Plan, RouteOption } from "./api";
import { RISK, hoursText, miles, timeText } from "./format";

type Props = {
  plan: Plan;
  selected: string | null;
  onSelect: (letter: string) => void;
  onFocus: (letter: string, index: number) => void;
};

function RiskBar({ route }: { route: RouteOption }) {
  return (
    <div className="risk-bar" role="img" aria-label={RISK.map((r, k) => `${r.label} ${miles(route.risk_miles[k])}`).join(", ")}>
      {route.risk_miles.map((m, k) =>
        m > 0 ? <i key={k} style={{ flexGrow: m, background: RISK[k].color }} title={`${RISK[k].label}: ${miles(m)}`} /> : null,
      )}
    </div>
  );
}

export default function RouteResults({ plan, selected, onSelect, onFocus }: Props) {
  const route = plan.routes.find((r) => r.letter === selected);
  const engine = plan.engine === "valhalla" ? "Valhalla truck routing (weight-aware)" : "OSRM routing at truck speeds (≤65 mph)";

  return (
    <div className="results">
      <div className="recommend">
        <div className="eyebrow">Recommended</div>
        <h2>
          Route {plan.recommended}
          <span>{plan.routes.find((r) => r.letter === plan.recommended)?.name}</span>
        </h2>
        <p>{plan.reason}</p>
      </div>
      {plan.warnings.map((w) => (
        <p key={w} className="warning">
          {w}
        </p>
      ))}

      <div className="route-list">
        {plan.routes.map((r) => (
          <button key={r.letter} className={`route-card${r.letter === selected ? " selected" : ""}`} aria-pressed={r.letter === selected} onClick={() => onSelect(r.letter)}>
            <div className="route-head">
              <b className="letter">{r.letter}</b>
              <span className="route-name">{r.name || "Unnamed roads"}</span>
              {r.letter === plan.recommended && <span className="tag">Best</span>}
            </div>
            <dl className="stats">
              <div>
                <dt>Distance</dt>
                <dd>{miles(r.distance_mi)}</dd>
              </div>
              <div>
                <dt>{plan.hos ? "Trip time" : "Drive time"}</dt>
                <dd title={plan.hos ? `${hoursText(r.drive_h)} driving + rest breaks` : undefined}>{hoursText(r.duration_h)}</dd>
              </div>
              <div>
                <dt>Arrive</dt>
                <dd>{timeText(r.arrival)}</dd>
              </div>
            </dl>
            <RiskBar route={r} />
            <div className="risk-summary">
              {r.risk_miles[4] > 0 && <span className="no-travel">No Travel {miles(r.risk_miles[4])}</span>}
              <span>Severe {miles(r.risk_miles[3])}</span>
              <span>High {miles(r.risk_miles[2])}</span>
              <span>Avg risk {r.avg_risk.toFixed(2)}</span>
              <span className="risk-pill" style={{ ["--c" as string]: RISK[r.max_risk].color }}>
                Worst: {RISK[r.max_risk].label}
              </span>
            </div>
          </button>
        ))}
      </div>

      {route && (
        <section className="checkpoints">
          <h3>
            Route {route.letter} checkpoints <span>every {plan.interval_mi} mi · weather at ETA</span>
          </h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Mile</th>
                  <th>ETA</th>
                  <th>Wind</th>
                  <th>Rain</th>
                  <th>Snow</th>
                  <th>Risk</th>
                </tr>
              </thead>
              <tbody>
                {route.checkpoints.map((cp, i) => (
                  <tr key={i} onClick={() => onFocus(route.letter, i)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && onFocus(route.letter, i)}>
                    <td>{Math.round(cp.mile)}</td>
                    <td>{timeText(cp.eta)}</td>
                    <td>
                      {Math.round(cp.wind)}
                      <small> /{Math.round(cp.gust)}</small>
                    </td>
                    <td>{cp.rain.toFixed(2)}</td>
                    <td>{cp.snow.toFixed(2)}</td>
                    <td>
                      <span className="risk-pill" style={{ ["--c" as string]: RISK[cp.risk].color }}>
                        {RISK[cp.risk].label}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="footnote">
            Wind mph (sustained /gust; risk uses sustained) · rain & snow in/hr · {plan.load_lb.toLocaleString()} lb load. {engine}; forecast by Open-Meteo.
          </p>
        </section>
      )}
    </div>
  );
}
