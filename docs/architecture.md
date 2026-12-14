# Architecture

## Application boundaries

`app.py` starts the local server. `chargeflow.create_app` configures Flask and registers the main blueprint. `config.py` reads environment settings, `database.py` owns SQLite connections/schema initialization/transactions, and `chargeflow/routes.py` coordinates request validation, authorization, queries, and template rendering.

The existing service modules keep external and domain work separate:

* `services/routing.py` calls Photon and OSRM-compatible endpoints and validates their responses.
* `services/map_service.py` validates station-map viewports, applies station filters, and aggregates dense results for the interactive map.
* `services/trip_planner.py` contains route-corridor station selection, energy/range estimates, objectives, and stop optimization.
* `services/engine.py` validates and invokes the C++ JSON executable.
* `services/charging.py` contains small charging calculations used by unit tests; current web routes do not call it.

Routes currently live in one blueprint module. This preserves the current architecture but means auth, trips, station discovery, reports, and admin simulations share one large request layer. Future domain-specific blueprints can be introduced without combining service or data files or changing endpoint contracts.

## Public station and trip flow

`scripts/import_india_stations.py` loads the ODbL EV Charge India snapshot into `map_stations`. The separate `stations`, `charging_ports`, `road_nodes`, and `road_edges` tables are synthetic admin/simulation data. Map, favorites, reports, trip plans, and import history use their own tables.

A driver submits addresses and a saved vehicle profile. The trip planner resolves addresses, gets a real road route, projects compatible/power-rated snapshot stations onto its corridor, and asks the router for road distances and times between up to 40 candidate stations, four waypoints, and the endpoints. A dynamic program selects feasible station stops against current battery percentage, reserve, battery health, and Wh/km. Alternative objectives rank estimated drive/charge time, stop count, or reported tariffs.

Return-trip planning estimates a top-up at the destination when the selected return charge target exceeds the arrival charge. It assumes a charger is available at the destination and states this assumption in the result. The authenticated station map requests only stations in the visible bounds and groups dense results server-side before the browser clusters individual markers. Google Maps navigation uses generated coordinates and exposes every consecutive segment when waypoint limits require splitting. Public map services and station data are best-effort; there is no live traffic, weather, CPO availability, or reservation integration.

## C++ simulation flow

The admin station assignment, electricity scheduler, and graph benchmark routes build JSON payloads and call `services/engine.py`. The adapter uses an allow-list, a fixed executable path, bounded input, an eight-second timeout, and no shell. The C++ main program parses JSON and dispatches to Dijkstra/A*, interval scheduling, min-cost flow, electricity-slot scheduling, or recommendation scoring. Those routes consume synthetic seed data and are not part of real trip planning.

`cpp_engine/CMakeLists.txt` builds the CLI and a native smoke target. `scripts/build_cpp.ps1` is a separate Windows g++ build path. Both list the same source modules, so keep those lists in sync when adding an algorithm.

## Database and security

Passwords use Werkzeug hashing. The application requires CSRF tokens on POST requests. Protected routes reload the user's role from SQLite rather than trusting a role value saved in the signed session. Database connections enable foreign keys and WAL; booking triggers reject overlapping active reservations on the same port, although public booking endpoints are retired.

Set a persistent, secret `FLASK_SECRET_KEY` when deploying. The development fallback generates a process-local key and invalidates sessions after restart. Set `CHARGEFLOW_COOKIE_SECURE=1` when serving over HTTPS. Admin accounts are created explicitly with `scripts/create_admin.py`; no default admin credentials exist.

## Legacy candidates retained

No legacy code has been removed. `templates/booking.html`, `templates/bookings.html`, and `templates/stations.html` are not rendered by current routes; `services/charging.py` and `routing.driving_table` are currently used by tests rather than the main route flow. Booking tables and the private station detail route remain for compatibility. Confirm external callers and historical data requirements before any cleanup.
