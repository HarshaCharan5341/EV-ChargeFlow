# EV ChargeFlow

EV ChargeFlow is an India-focused EV charging discovery and road-trip planning app. Drivers maintain vehicle profiles, enter addresses, and get an estimated route with compatible station stops. The admin simulation and C++ algorithm tools use a separate synthetic network.

## Run locally on Windows

Requirements: Python 3.10 or newer and a C++17 compiler. CMake is needed for the C++ smoke-test target; g++ alone can build the application engine.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:FLASK_SECRET_KEY = "replace-with-a-long-random-secret"
powershell -ExecutionPolicy Bypass -File scripts/build_cpp.ps1
python scripts/seed_database.py
python scripts/import_india_stations.py
python scripts/create_admin.py
python app.py
```

Open `http://127.0.0.1:5000`. `scripts/setup.ps1` installs dependencies, builds the engine, and seeds the synthetic network; import station data and create an admin separately. `.env.example` documents environment variables but Flask does not load `.env` files by itself. Set the variables in PowerShell or your process manager. For HTTPS hosting, set `CHARGEFLOW_COOKIE_SECURE=1` and configure a persistent secret key.

The local station snapshot is included in `data/india_charging_stations.csv`. Refresh it with `python scripts/import_india_stations.py --refresh --reset`; that command downloads the upstream CSV and replaces the imported snapshot. Dataset attribution and ODbL terms are documented in [docs/EV_Charge_India_ODbL.md](docs/EV_Charge_India_ODbL.md).

## Render Free deployment (Docker)

The `Dockerfile` builds the C++17 engine for Linux, packages `data/india_charging_stations.csv`, imports the station snapshot, and seeds the separate simulation network while building the image. At container startup, Flask applies its non-destructive schema creation/additive migrations; it does not re-import, reset, or reseed the database. Gunicorn serves the existing `app:app` WSGI entry point. The Render blueprint in `render.yaml` sets the database and engine paths, enables secure cookies, and uses `/login` as the health check.

To build and run the image locally with Docker Desktop from PowerShell:

```powershell
docker build -t ev-chargeflow .
$env:FLASK_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
docker run --rm -p 10000:10000 -e PORT=10000 -e FLASK_SECRET_KEY="$env:FLASK_SECRET_KEY" ev-chargeflow
```

Open `http://127.0.0.1:10000/login`. The container refuses to start without `FLASK_SECRET_KEY`; for Render, use the generated stable value in `render.yaml` and do not replace it on ordinary restarts. To provision an admin, set `CHARGEFLOW_ADMIN_USERNAME`, `CHARGEFLOW_ADMIN_EMAIL`, and `CHARGEFLOW_ADMIN_PASSWORD` as environment secrets. All three are optional; if any are set, all are required. Bootstrap is idempotent and will not change an existing admin password or create a second account using the same username/email. Never put these values in source files or the image.

**Render Free uses ephemeral storage.** SQLite changes—including registrations, saved trips, reports, and admin-created data—are not durable and may be lost when the service spins down, restarts, or is redeployed. The station CSV is included in each image so the station database can be rebuilt, but user-generated data cannot be recovered from that snapshot. Use a paid persistent disk for durable SQLite, or choose another persistent database before treating the service as production. The free service can also spin down when idle, so expect a cold start.

## Driver features and estimate limits

Vehicle profiles include brand/model, usable battery capacity, current and target charge, connector, charging-power limit, battery health, and optional city/highway consumption. Model pack-size options are references; confirm usable capacity and real-world consumption for the exact trim.

Trip planning supports up to four waypoints, up to three OSRM route alternatives, fastest/fewest-stops/lowest-reported-cost objectives, return trips, optional toll avoidance, and required/avoided station IDs. Range uses usable capacity after battery-health adjustment and the entered Wh/km consumption. A return trip can estimate a recharge at the destination to the selected return charge level; destination charger availability is assumed and not verified. Station search includes state, text, connector, power, and favorite filters. Drivers can save stations, report corrections for admin review, and export station CSV. Trips can be saved, printed, shared by unlisted link, or exported as GPX.

The station list is a point-in-time EV Charge India snapshot. Photon geocoding, OSRM routing, and OpenStreetMap tiles use external public services; their availability and limits apply. Configure your own compatible services with `GEOCODER_URL` and `ROUTE_ENGINE_URL` for production use. ChargeFlow has no live charger availability, traffic, weather, charging curves, live tariffs, payment, or reservation integration. Charging time assumes reported station power capped by the vehicle limit and 90% efficiency. Treat route and range output as estimates and confirm with the vehicle and operator before travel.

Bookings from the original demo remain in the database schema for compatibility, but public booking and cancellation routes return HTTP 410. Drivers hand off to the charging operator.

## Admin simulation and C++ engine

The private admin tools demonstrate station-demand min-cost assignment, synthetic electricity-slot scheduling, and Dijkstra/A* comparisons on a reproducible 100-node, 260-edge synthetic graph. They do not model the real India station map. The C++ CLI accepts one JSON object on stdin and emits one JSON object on stdout. Its algorithms are `dijkstra`, `astar`, `schedule`, `min_cost_flow`, `energy_schedule`, and `recommend`; contracts and assumptions are in [docs/algorithms.md](docs/algorithms.md).

## Checks

Install development dependencies and build the C++ test target:

```powershell
python -m pip install -r requirements-dev.txt
cmake -S cpp_engine -B build -DBUILD_TESTING=ON
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
python -m pytest -q
python scripts/check_engine.py
python scripts/integration_check.py
```

The Python planner tests replace only Photon/OSRM responses; they run the actual station-selection optimizer. Engine tests run the compiled C++ executable through the actual Python adapter. The integration script exercises driver trip planning and admin simulation routes without making public network requests. GitHub Actions runs the C++ build/smoke test, Python tests, engine contract check, and workflow integration check.

See [docs/architecture.md](docs/architecture.md), [docs/api.md](docs/api.md), and [docs/database.md](docs/database.md) for detailed system boundaries.
