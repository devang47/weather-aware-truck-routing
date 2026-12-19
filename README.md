# Weather-Aware Truck Routing

A React + Django app that helps a truck driver choose the safest route. It weighs forecast weather at the
**time the truck reaches each point**, the load weight, and travel time.

**Live demo:** https://weather-aware-truck-routing-xi-orcin.vercel.app · **Walkthrough:** _add the Loom link here_

![Planner showing three Denver → Salt Lake City routes, risk-coloured checkpoints and the corridor heatmap](docs/screenshot.png)

## What it does

1. You enter an origin, a destination, a departure time, the load weight and a checkpoint spacing (10, 25 or 50 mi).
2. The backend gets **3 route options**, places a checkpoint every N miles on each one (plus the destination), and
   computes each checkpoint's **ETA**.
3. For each checkpoint it reads the hourly forecast **at that ETA**: sustained wind, rain and snow per hour.
4. It classifies every checkpoint with the risk and load rules, and converts the result to **miles at each risk level**.
5. It ranks the routes and explains the choice ("Fewest Severe miles: 0 mi vs 34 mi on Route B").
6. The map shows all routes, with the selected route coloured by risk. It also shows checkpoint popups (ETA, wind/gust,
   rain, snow, risk and the factor behind it), route summary chips, and a **weather heatmap over the trip corridor**.
   A **0–48 h slider** controls the heatmap. A truck marker shows where the truck is at the chosen hour.

## How it works

```
React (Vite, MapLibre GL)  ──POST /api/plan──▶  Django
                                                 ├─ Photon        geocoding (free text → lat/lon)
                                                 ├─ Valhalla      truck routing, weight-aware   ┐ one engine
                                                 ├─ OSRM          long-haul fallback            ┘ per trip
                                                 └─ Open-Meteo    hourly forecast, many points per request
```

All providers are free and keyless, so the app runs with no secrets.

| File | Responsibility |
| --- | --- |
| `backend/planner/risk.py` | The spec's risk table and load rules (pure functions) |
| `backend/planner/plan.py` | Routes → checkpoints → ETA → weather → risk → ranking; HOS; corridor grid |
| `backend/planner/providers.py` | Valhalla / OSRM / Open-Meteo / Photon clients, caching, batching |
| `backend/planner/geo.py` | Haversine and a polyline you can query by mile |
| `backend/planner/views.py` | Input validation and the two endpoints |
| `frontend/src/MapView.tsx` | Map layers, heatmap, slider, truck marker, popups |
| `frontend/src/RouteResults.tsx` | Recommendation, route cards, checkpoint table |

### Routes

- **Valhalla** with `truck` costing is used for trips up to 600 mi straight-line. The gross weight (load + 35,000 lb
  tare) is passed so weight-restricted roads are avoided. The public server rejects trips over 1,500 km straight-line,
  so longer hauls use **OSRM** and limit every segment to 65 mph to approximate truck speed. A Valhalla outage also
  falls back to OSRM. The response reports which engine was used.
- Both engines return the fastest route plus their own alternatives. When they return fewer than three, the app
  routes through points offset to the left and right of the main route. A detour is kept only if it takes at most
  1.5× the fastest time and shares less than 80% of its miles with any other option. If no third distinct road
  exists (for example, two cities joined by one highway), the app shows a warning instead of a duplicate route.

### Checkpoints and ETA

- Checkpoints are placed at miles `0, N, 2N, …` plus the destination. Each checkpoint stands for the miles halfway to
  its neighbours, so the risk miles add up exactly to the route length.
- The ETA comes from the routing engine's per-segment times, interpolated to the checkpoint's position.
- **Hours of service** (on by default): the app adds a 30-min break once a shift passes 8 h of driving, and 10 h off
  duty after every 11 h. Without this, a 45 h drive would be modelled as continuous, and the weather timing for the
  second half of the trip would be wrong by about a day. It does not model the 14 h window or the 70 h cycle.

### Weather at ETA

Open-Meteo returns **sustained wind speed in mph** at each hour. It returns **rain + showers** and **snowfall** in
inches, as the total for the hour *ending* at each timestamp. So the app reads wind at the nearest hour, and rain and
snow at the hour that contains the ETA. Gusts are shown but do not drive the risk, because the table says "Wind".

### Risk rules

| Condition | Low | Moderate | High | Severe | No Travel |
| --- | --- | --- | --- | --- | --- |
| Wind | <25 mph | 25–34 | 35–44 | 45–54 | ≥55 |
| Rain | <0.10 in/hr | 0.10–0.25 | 0.25–0.50 | 0.50–1.00 | >1.00 |
| Snow | <0.5 in/hr | 0.5–1.0 | 1.0–2.0 | 2.0–3.0 | >3.0 |

Load rules: ≥55 mph is No Travel for any load. 45–54 mph with more than 30,000 lb is No Travel. 35–44 mph with more
than 40,000 lb is Severe. A checkpoint's risk is the worst of wind, rain and snow.

**Boundary choices:** the table repeats some endpoints (rain 0.25 is listed under both Moderate and High). A value on
a shared endpoint goes to the **higher** level, the cautious choice for a safety rule. The No Travel column is
followed exactly as written (`>1.00`, `>3.0`, `≥55`). Wind bands are whole mph, so 34.6 mph is still Moderate.

### Recommendation

Routes are sorted by: **No Travel miles** → **Severe miles** → **High miles** → **average risk** (mile-weighted,
Low = 0 … No Travel = 4) → **trip time**. No Travel comes first because it is worse than Severe. The spec lists
criteria 1–4 in order, so the app treats them strictly in that order rather than as a weighted score. If every route
crosses No Travel conditions, the app suggests a later departure.

### Heatmap

- The backend builds a regular grid about 2 cells either side of every route. The spacing grows with trip length so
  the grid stays at or under 160 points. It fetches 49 hourly values (departure hour to +48 h) per point, in the same
  weather request as the checkpoints.
- Every hour of every variable is sent once. Moving the slider changes only the MapLibre `heatmap-weight` property
  (`["get", "h12"]`), so scrubbing and playback never re-upload data and stay at full frame rate.
- The grid is regular and the kernel radius is 1.5 cells, converted to pixels at every zoom. Heatmap density
  therefore tracks the local value rather than the point count. Each variable is scaled so its Moderate, High, Severe
  and No Travel bands fall on the same colours as the risk view. A yellow wind area means the same thing as a yellow
  risk area.

### Staying inside free API limits

Open-Meteo's free tier counts each location as one call (600 per minute). To stay inside it, the app:

- removes duplicate locations,
- caches forecasts for each location for 30 min and each full plan for 10 min,
- looks up checkpoint weather on a 0.02° grid (about 1.4 mi), which is finer than the forecast models. The grid
  only gets coarser when a very long trip would need more than 400 distinct locations; for example, NYC → LA at 10 mi
  spacing uses about 0.34°.

Several large plans in the same minute can still hit the limit; the app then shows a clear "try again in a minute"
message. Setting `OPEN_METEO_API_KEY` switches to the commercial endpoint.

## Running locally

Requires Python 3.12+ and Node 20+.

```bash
# backend (http://127.0.0.1:8000)
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt
DEBUG=1 .venv/bin/python manage.py runserver

# frontend dev server with hot reload (http://localhost:5173, proxies /api to Django)
cd frontend
npm install && npm run dev
```

Or run everything as one container:

```bash
docker build -t truck-routing . && docker run -p 8000:8000 truck-routing
```

### Tests

```bash
cd backend && .venv/bin/python manage.py test planner
```

The tests cover every risk band edge, all three load rules, worst-condition selection, checkpoint placement and mile
attribution, hours-of-service timing, polyline decoding, the recommendation order and its explanation, and API
validation.

## Deploying

The app needs no secrets or database, so all of these work on a free plan.

| Option | Setup | Cold start | Notes |
| --- | --- | --- | --- |
| **Vercel** (recommended) | `vercel.json` (services) | ~1–2 s | No card needed; `frontend` (Vite) and `backend` (Django) services on one domain |
| **Render** | `render.yaml` (Docker) | ~1 min after 15 min idle | No card needed; 750 free hours/month |
| **Koyeb** | `Dockerfile` | a few seconds after 1 h idle | May ask for card verification |

**Vercel:** go to [vercel.com/new](https://vercel.com/new), import this repo and click **Deploy**. Leave every
setting as it is. `vercel.json` defines two services: `frontend` serves every path, and `backend` (Django) serves
`/api/*` with the full path, so its routes stay `api/plan` and `api/geocode`. Run both locally with `vercel dev`. From the CLI: `npx vercel --prod`. On Vercel the cache only lasts
while an instance stays warm; it is a speed-up, not a requirement.

**Render:** go to [dashboard.render.com](https://dashboard.render.com) → **New → Blueprint**, pick this repo, then
**Apply**. It builds the `Dockerfile`, so Django serves both the API and the React app.

**Koyeb (or any Docker host such as Fly.io, Railway or Cloud Run):** create a web service from this GitHub repo with
the **Dockerfile** builder and expose port 8000. The container listens on `$PORT` and defaults to 8000.

CI (`.github/workflows/ci.yml`) runs the backend tests, the frontend type-check and build, and a Docker build on
every push.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | dev value | Not used for sessions (there are none); set it anyway in production |
| `ALLOWED_HOSTS` | `*` | Comma-separated host names |
| `OPEN_METEO_API_KEY` | – | Optional; lifts the free-tier rate limit |
| `VALHALLA_URL`, `OSRM_URL`, `PHOTON_URL`, `OPEN_METEO_URL` | public servers | Point at self-hosted instances |

## Known limitations

- The public routing servers are best-effort. OSRM uses a car network (time is limited to truck speed, but there are
  no truck restrictions). Self-hosting Valhalla removes the distance cap so every trip can use truck costing.
- Forecasts only reach 16 days ahead, so departures are limited to the next 7 days.
- The cache is in-process (one gunicorn worker with threads). Use Redis if you run more than one instance.
