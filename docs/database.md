# Database

`database/schema.sql` creates the SQLite schema. `database.py` opens request-scoped connections, enables foreign keys and WAL, applies the schema, and adds compatibility columns for older vehicle and map-station databases. There is not yet a versioned migration table; compatibility changes are currently expressed as idempotent DDL plus explicit column checks in `init_db()`.

## Tables

* `users`, `vehicles`: accounts and vehicle profiles. Vehicles include brand/model, usable kWh, current/target percentage, connector, maximum power, mixed/city/highway Wh/km, and battery health.
* `stations`, `charging_ports`, `road_nodes`, `road_edges`, `electricity_prices`: synthetic admin-network and simulation input.
* `bookings`, `charging_sessions`: retained booking/session schema from the demonstrator. Public booking routes are retired and return HTTP 410.
* `optimization_runs`: input/result history for admin simulation algorithms.
* `map_stations`: imported India open-data locations, reported connector/power/tariff/source metadata, and approved accessibility notes.
* `station_favorites`: unique user/station saves.
* `station_reports`: driver corrections and their admin review status.
* `station_import_runs`: import timestamp, processed/skipped counts, and CSV SHA-256. This is snapshot import history, not a per-record change log.
* `trip_plans`: saved serialized itinerary, owner, and optional unique share token.

Indexes support port booking intervals/history, station geography/state/operator, report review queues, and trip history. Unique constraints cover account names/emails, station-port numbering, source station IDs, per-user favorites, trip tokens, and one charging session per booking.

## Integrity behavior

SQLite foreign keys are enabled for every connection. Booking checks require positive energy, nonnegative cost, and an end after the start. Insert and update triggers reject overlapping `pending`, `confirmed`, or `active` reservations on the same port; comparisons use SQLite `julianday` to handle timestamp offsets. Adjacent bookings and different ports are allowed. Cancelled/completed bookings do not reserve the port. Current user-facing routes do not write bookings.

## Station snapshot lifecycle

`scripts/import_india_stations.py` imports `data/india_charging_stations.csv`. Re-running without `--reset` upserts current source IDs but may retain rows removed from a newer source snapshot. Use `python scripts/import_india_stations.py --refresh --reset` to download and replace the complete snapshot. The import log stores source hash and counts; it does not calculate row-level additions, edits, or removals.

The local `database/chargeflow.sqlite3` is application state, not a schema/source file. It is ignored by Git and should be backed up separately if account or trip history matters.
