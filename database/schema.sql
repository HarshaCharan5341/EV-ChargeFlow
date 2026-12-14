PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('driver','admin')), is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS vehicles(id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, brand TEXT NOT NULL DEFAULT 'Other', model TEXT NOT NULL, battery_kwh REAL NOT NULL CHECK(battery_kwh>0), battery_percent REAL NOT NULL CHECK(battery_percent BETWEEN 0 AND 100), target_percent REAL NOT NULL CHECK(target_percent BETWEEN 0 AND 100), max_power_kw REAL NOT NULL CHECK(max_power_kw>0), connector TEXT NOT NULL, real_world_wh_per_km REAL NOT NULL DEFAULT 180 CHECK(real_world_wh_per_km BETWEEN 50 AND 1000), battery_health_pct REAL NOT NULL DEFAULT 100 CHECK(battery_health_pct BETWEEN 50 AND 100), city_wh_per_km REAL, highway_wh_per_km REAL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS stations(id INTEGER PRIMARY KEY, name TEXT NOT NULL, location TEXT NOT NULL, node_id INTEGER NOT NULL, x REAL NOT NULL, y REAL NOT NULL, power_kw REAL NOT NULL CHECK(power_kw>0), price_kwh REAL NOT NULL CHECK(price_kwh>=0), status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','maintenance','inactive')), connectors TEXT NOT NULL, opening_hours TEXT NOT NULL DEFAULT '00:00-23:59', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS charging_ports(id INTEGER PRIMARY KEY, station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE, port_number INTEGER NOT NULL, power_kw REAL NOT NULL CHECK(power_kw>0), connector TEXT NOT NULL, UNIQUE(station_id,port_number));
CREATE TABLE IF NOT EXISTS road_nodes(id INTEGER PRIMARY KEY, x REAL NOT NULL, y REAL NOT NULL);
CREATE TABLE IF NOT EXISTS road_edges(id INTEGER PRIMARY KEY, from_node INTEGER NOT NULL REFERENCES road_nodes(id), to_node INTEGER NOT NULL REFERENCES road_nodes(id), distance REAL NOT NULL CHECK(distance>0), speed_kmh REAL NOT NULL CHECK(speed_kmh>0), directed INTEGER NOT NULL DEFAULT 0 CHECK(directed IN (0,1)), UNIQUE(from_node,to_node));
CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), vehicle_id INTEGER NOT NULL REFERENCES vehicles(id), station_id INTEGER NOT NULL REFERENCES stations(id), port_id INTEGER NOT NULL REFERENCES charging_ports(id), start_utc TEXT NOT NULL, end_utc TEXT NOT NULL, energy_kwh REAL NOT NULL CHECK(energy_kwh>0), cost REAL NOT NULL CHECK(cost>=0), status TEXT NOT NULL CHECK(status IN ('pending','confirmed','active','completed','cancelled')) DEFAULT 'confirmed', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, CHECK(end_utc>start_utc));
CREATE INDEX IF NOT EXISTS bookings_port_interval ON bookings(port_id,start_utc,end_utc,status);
CREATE INDEX IF NOT EXISTS bookings_user_history ON bookings(user_id,created_at DESC);
CREATE TRIGGER IF NOT EXISTS bookings_prevent_port_overlap_insert
BEFORE INSERT ON bookings
WHEN NEW.status IN ('pending','confirmed','active')
BEGIN
  SELECT RAISE(ABORT,'charging port already has an overlapping booking')
  WHERE EXISTS(SELECT 1 FROM bookings b WHERE b.port_id=NEW.port_id AND b.status IN ('pending','confirmed','active') AND julianday(NEW.start_utc)<julianday(b.end_utc) AND julianday(NEW.end_utc)>julianday(b.start_utc));
END;
CREATE TRIGGER IF NOT EXISTS bookings_prevent_port_overlap_update
BEFORE UPDATE OF port_id,start_utc,end_utc,status ON bookings
WHEN NEW.status IN ('pending','confirmed','active')
BEGIN
  SELECT RAISE(ABORT,'charging port already has an overlapping booking')
  WHERE EXISTS(SELECT 1 FROM bookings b WHERE b.id<>NEW.id AND b.port_id=NEW.port_id AND b.status IN ('pending','confirmed','active') AND julianday(NEW.start_utc)<julianday(b.end_utc) AND julianday(NEW.end_utc)>julianday(b.start_utc));
END;
CREATE TABLE IF NOT EXISTS charging_sessions(id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id), started_utc TEXT, ended_utc TEXT, energy_kwh REAL NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'planned');
CREATE TABLE IF NOT EXISTS electricity_prices(id INTEGER PRIMARY KEY, station_id INTEGER REFERENCES stations(id) ON DELETE CASCADE, starts_utc TEXT NOT NULL, ends_utc TEXT NOT NULL, price_kwh REAL NOT NULL CHECK(price_kwh>=0), CHECK(ends_utc>starts_utc));
CREATE TABLE IF NOT EXISTS optimization_runs(id INTEGER PRIMARY KEY, algorithm TEXT NOT NULL, input_json TEXT NOT NULL, result_json TEXT NOT NULL, elapsed_ms REAL NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS ports_station ON charging_ports(station_id);
CREATE TABLE IF NOT EXISTS map_stations(id INTEGER PRIMARY KEY, source_id TEXT NOT NULL UNIQUE, name TEXT NOT NULL, operator TEXT, network TEXT, state TEXT, district TEXT, city TEXT, address TEXT, postcode TEXT, latitude REAL NOT NULL, longitude REAL NOT NULL, connectors_text TEXT, max_power_kw REAL, ac_points INTEGER, dc_points INTEGER, total_points INTEGER, access TEXT, pricing TEXT, phone TEXT, source_url TEXT, data_sources TEXT NOT NULL, source_count INTEGER NOT NULL DEFAULT 1, source_updated_at TEXT, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, accessibility_notes TEXT);
CREATE INDEX IF NOT EXISTS map_stations_geo ON map_stations(latitude,longitude);
CREATE INDEX IF NOT EXISTS map_stations_state_city ON map_stations(state,city);
CREATE INDEX IF NOT EXISTS map_stations_operator ON map_stations(operator);
CREATE TABLE IF NOT EXISTS station_favorites(user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, station_id INTEGER NOT NULL REFERENCES map_stations(id) ON DELETE CASCADE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(user_id,station_id));
CREATE TABLE IF NOT EXISTS station_reports(id INTEGER PRIMARY KEY, station_id INTEGER NOT NULL REFERENCES map_stations(id) ON DELETE CASCADE, reporter_id INTEGER REFERENCES users(id) ON DELETE SET NULL, report_json TEXT NOT NULL, note TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT);
CREATE INDEX IF NOT EXISTS station_reports_status ON station_reports(status,submitted_at);
CREATE TABLE IF NOT EXISTS station_import_runs(id INTEGER PRIMARY KEY, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, rows_seen INTEGER NOT NULL, rows_skipped INTEGER NOT NULL, source_sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trip_plans(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, origin TEXT NOT NULL, destination TEXT NOT NULL, plan_json TEXT NOT NULL, share_token TEXT UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS trip_plans_user_created ON trip_plans(user_id,created_at DESC);
