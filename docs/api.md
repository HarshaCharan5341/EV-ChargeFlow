# Web routes and service interfaces

The web app is server-rendered Flask HTML, not a JSON REST API. `chargeflow/routes.py` is the current blueprint and uses the helpers in `chargeflow/services/`.

## Driver routes

| Route | Purpose |
|---|---|
| `GET/POST /register`, `GET/POST /login`, `POST /logout` | Account access; POSTs require the session CSRF token. |
| `GET /dashboard`, `GET/POST /vehicles`, `POST /vehicles/<id>/update` | Driver overview and vehicle profiles. |
| `GET/POST /recommendations` | Address-to-address trip planning; successful plans are saved to trip history. |
| `GET /trips`, `GET /trips/<id>` | List and view the signed-in user's saved plans. |
| `POST /trips/<id>/share`, `GET /shared-trip/<token>` | Create an unlisted public view link; anyone holding the token can view that trip. |
| `GET /trips/<id>/export.gpx` | Export a saved trip route. |
| `GET /india-map`, `GET /india-map/export.csv` | Browse, filter, and export the imported India snapshot. |
| `GET /india-map/stations` | Authenticated viewport-based station JSON; validates bounds, zoom, and filters and returns dense results as counted clusters. |
| `GET /india-stations/<id>` | Station details and operator hand-off. |
| `POST /india-stations/<id>/report` | Queue a station correction for admin review. |
| `POST /stations/<id>/favorite`, `GET /favorites` | Save and list favorite public stations. |

The private `/stations/<id>` route renders a synthetic station record. `/stations` redirects to the public India map. `/book/<id>`, `/bookings`, and booking cancellation return HTTP 410 because ChargeFlow cannot confirm or cancel operator reservations.

## Trip request inputs and output

A trip requires a saved vehicle, India origin and destination, current charge, reserve, and station corridor width. Optional inputs include up to four address waypoints, return-trip planning, destination return-charge target, fastest/fewest-stops/lowest-reported-cost objective, toll avoidance, consumption profile, extra consumption allowance, departure time, and required/avoided station IDs.

Photon resolves addresses. OSRM supplies the route geometry and up to three route alternatives. Compatible, power-rated stations are projected onto the route corridor; an OSRM table compares road distance and duration among endpoints, waypoints, and up to 40 candidates. The table adapter allows up to 46 coordinates in total (40 stations, four waypoints, origin, destination). The planner preserves the chosen battery reserve and reports estimated stops, battery profile, driving time, charging time, and reported tariff totals where all required rates are available. Google Maps navigation uses the resolved endpoint and station coordinates; journeys are exposed as ordered consecutive segments when Google Maps waypoint or URL limits require splitting.

Range is calculated from `battery_kwh * battery_health_pct / 100`, charge percentages, and selected Wh/km consumption. A destination recharge for a return trip assumes a charger is available; it is included in the estimated charge time and disclosed in the result. Charge-time estimates use the lower of station and vehicle power and 90% efficiency; they do not model charging curves.

## External map services

`GEOCODER_URL` configures a Photon-compatible service; `ROUTE_ENGINE_URL` configures an OSRM-compatible route/table service. Both default to public demo services with no uptime guarantee. The adapter bounds timeouts and input sizes, validates response shapes, throttles requests per process, and reports provider errors. Optional route alternatives and toll-exclusion parameters are retried without those options after HTTP 400; the result records whether toll exclusion was actually applied. No straight-line distance is presented as a road route.

`GET /india-map/stations` takes `west`, `south`, `east`, `north`, and `zoom` query parameters, plus the same text, state, connector, minimum-power, and favorite filters as the map page. It returns individual station details for at most 2,000 matches; larger viewports return spatially aggregated cluster centers and exact counts, so the browser does not receive every station at once. The existing latitude/longitude index supports viewport filtering. The map uses Leaflet and Leaflet.markercluster with OpenStreetMap tiles and attribution; tile and station-loading failures are surfaced in the map UI. The CSV export neutralizes spreadsheet formula-leading text.

## Admin routes and C++ engine

Admin-only routes are `/admin`, `/admin/station-reports`, `/admin/stations`, `/admin/optimization`, `/admin/energy`, and `/admin/benchmarks`. Driver-submitted corrections require an admin decision. The last three simulation pages call the C++ engine through `chargeflow/services/engine.py`; they use synthetic network data, not public station availability.

The Python adapter accepts only six allow-listed algorithm names, bounds JSON input to 8 MB, invokes one configured/discovered executable without a shell, and applies an eight-second timeout. Process startup, timeout, invalid JSON/response shape, and algorithm validation errors are surfaced as service errors. See [algorithms.md](algorithms.md) for JSON contracts.
