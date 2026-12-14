import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from chargeflow import create_app
from database import get_db

playwright_sync = pytest.importorskip("playwright.sync_api")
sync_playwright = playwright_sync.sync_playwright


class _MockGeoRouter:
    """Controllable local HTTP server standing in for Photon and OSRM."""

    def __init__(self):
        self.mode = "ok"
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                raw_path, _, raw_query = self.path.partition("?")
                if parent.mode == "error_500":
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"message":"upstream down"}')
                    return
                if parent.mode == "bad_json":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"not-valid-json{{{")
                    return
                if raw_path == "/api/":
                    q = (parse_qs(raw_query).get("q") or [""])[0].casefold()
                    if "unknown" in q or "nowhere" in q:
                        body = {"features": []}
                    elif "london" in q:
                        body = {
                            "features": [
                                {
                                    "geometry": {"coordinates": [-0.12, 51.5]},
                                    "properties": {"name": "London", "country": "UK"},
                                }
                            ]
                        }
                    elif "vijayawada" in q:
                        body = {
                            "features": [
                                {
                                    "geometry": {"coordinates": [80.648, 16.506]},
                                    "properties": {
                                        "name": "Vijayawada",
                                        "city": "Vijayawada",
                                        "state": "Andhra Pradesh",
                                        "country": "India",
                                    },
                                }
                            ]
                        }
                    elif "suryapet" in q:
                        body = {
                            "features": [
                                {
                                    "geometry": {"coordinates": [79.51, 17.14]},
                                    "properties": {
                                        "name": "Suryapet",
                                        "city": "Suryapet",
                                        "state": "Telangana",
                                        "country": "India",
                                    },
                                }
                            ]
                        }
                    else:
                        body = {
                            "features": [
                                {
                                    "geometry": {"coordinates": [78.38, 17.44]},
                                    "properties": {
                                        "name": "Hitech City",
                                        "city": "Hyderabad",
                                        "state": "Telangana",
                                        "country": "India",
                                    },
                                }
                            ]
                        }
                    self._json(body)
                elif raw_path.startswith("/route/v1/driving/"):
                    raw_coords = raw_path.split("/route/v1/driving/")[1]
                    pts = [
                        [float(x) for x in pair.split(",")]
                        for pair in raw_coords.split(";")
                    ]
                    if parent.mode == "no_route":
                        self._json({"code": "NoRoute", "routes": []})
                        return
                    dist = 275_000.0
                    dur = 14_400.0
                    if len(pts) >= 2 and abs(pts[0][0] - pts[-1][0]) < 0.01:
                        dist = 0.0
                    self._json(
                        {
                            "code": "Ok",
                            "routes": [
                                {
                                    "distance": dist,
                                    "duration": dur,
                                    "geometry": {"coordinates": pts},
                                }
                            ],
                        }
                    )
                elif raw_path.startswith("/table/v1/driving/"):
                    raw_coords = raw_path.split("/table/v1/driving/")[1]
                    pts = [
                        [float(x) for x in pair.split(",")]
                        for pair in raw_coords.split(";")
                    ]
                    origin_lon = pts[0][0]
                    dest_lon = pts[-1][0]
                    span = (
                        dest_lon - origin_lon
                        if abs(dest_lon - origin_lon) > 1e-6
                        else 1.0
                    )
                    pos = [(p[0] - origin_lon) / span * 275_000.0 for p in pts]
                    distances = [[abs(a - b) for b in pos] for a in pos]
                    durations = [[d / 1000.0 * 52.0 for d in row] for row in distances]
                    self._json(
                        {
                            "code": "Ok",
                            "distances": distances,
                            "durations": durations,
                        }
                    )
                else:
                    self.send_response(404)
                    self.end_headers()

            def _json(self, obj):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class _LiveFlaskServer:
    def __init__(self, app):
        self.server = make_server("127.0.0.1", 0, app, threaded=True)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()


def _seed_test_db(app):
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('opsadmin','admin@test.local',?,'admin')",
            (generate_password_hash("AdminPass123!"),),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('driver1','driver1@test.local',?,'driver')",
            (generate_password_hash("DriverPass123!"),),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('otherdriver','other@test.local',?,'driver')",
            (generate_password_hash("OtherPass123!"),),
        )
        driver1_id = db.execute(
            "SELECT id FROM users WHERE username='driver1'"
        ).fetchone()["id"]
        other_id = db.execute(
            "SELECT id FROM users WHERE username='otherdriver'"
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO vehicles(owner_id,brand,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector,real_world_wh_per_km,city_wh_per_km,highway_wh_per_km,battery_health_pct) VALUES(?,'Tata Motors','Nexon.ev',45,75,90,50,'CCS',160,150,185,96)",
            (driver1_id,),
        )
        db.execute(
            "INSERT INTO vehicles(owner_id,brand,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector,real_world_wh_per_km) VALUES(?,'MG','Comet EV',40,70,80,22,'Type 2',140)",
            (driver1_id,),
        )
        db.execute(
            "INSERT INTO vehicles(owner_id,brand,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector,real_world_wh_per_km) VALUES(?,'MG','ZS EV',50,70,80,75,'CCS',180)",
            (other_id,),
        )
        for i in range(6):
            db.execute(
                "INSERT INTO road_nodes(id,x,y) VALUES(?,?,?)", (i, i * 10.0, 0.0)
            )
        for i in range(5):
            db.execute(
                "INSERT INTO road_edges(from_node,to_node,distance,speed_kmh) VALUES(?,?,?,?)",
                (i, i + 1, 10.0, 50.0),
            )
        db.execute(
            "INSERT INTO stations(name,location,node_id,x,y,power_kw,price_kwh,status,connectors) VALUES('Sim Hub 1','Sector 1',1,10,0,50,15,'active','CCS')"
        )
        sid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        for p in (1, 2):
            db.execute(
                "INSERT INTO charging_ports(station_id,port_number,power_kw,connector) VALUES(?,?,50,'CCS')",
                (sid, p),
            )
        for h in range(24):
            db.execute(
                "INSERT INTO electricity_prices(station_id,starts_utc,ends_utc,price_kwh) VALUES(?,?,?,?)",
                (
                    sid,
                    f"2026-01-01T{h:02d}:00:00+00:00",
                    f"2026-01-01T{h:02d}:59:59+00:00",
                    10.0 + (h % 6),
                ),
            )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('network-simulation','sim@test.local',?,'driver')",
            (generate_password_hash("SimPass123456!"),),
        )
        sim_id = db.execute(
            "SELECT id FROM users WHERE username='network-simulation'"
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO vehicles(owner_id,brand,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(?,'Tata Motors','Nexon.ev',45,20,80,50,'CCS')",
            (sim_id,),
        )
        db.execute(
            """INSERT INTO map_stations(source_id,name,operator,state,city,address,latitude,longitude,connectors_text,max_power_kw,total_points,pricing,source_url,data_sources,source_updated_at)
               VALUES('e2e:1','Suryapet Fast Hub','Tata Power','Telangana','Suryapet','NH65 Highway',17.14,79.51,'CCS2@60kW',60,2,'Rs 18/kWh','https://operator.example/suryapet','OpenChargeMap','2026-01-10')"""
        )
        db.execute(
            """INSERT INTO map_stations(source_id,name,operator,state,city,address,latitude,longitude,connectors_text,max_power_kw,total_points,pricing,source_url,data_sources,source_updated_at)
               VALUES('e2e:2','Kodad AC Point','Jio-bp','Telangana','Kodad','Main Road',16.99,79.96,'Type 2@22kW',22,1,'Rs 14/kWh','https://operator.example/kodad','OpenChargeMap','2026-01-11')"""
        )
        db.execute(
            """INSERT INTO map_stations(source_id,name,operator,state,city,address,latitude,longitude,connectors_text,max_power_kw,total_points,pricing,source_url,data_sources,source_updated_at)
               VALUES('e2e:3','Missing Info Charger',NULL,'Andhra Pradesh','Guntur',NULL,16.30,80.43,NULL,NULL,NULL,NULL,NULL,'Community',NULL)"""
        )
        db.execute(
            """INSERT INTO map_stations(source_id,name,operator,state,city,address,latitude,longitude,connectors_text,max_power_kw,total_points,pricing,source_url,data_sources,source_updated_at)
               VALUES('e2e:4','=HYPERLINK("http://bad")','BadOp','Karnataka','Bengaluru','MG Road',12.97,77.59,'CCS2@50kW',50,1,'Rs 20/kWh',NULL,'Test','2025-01-01')"""
        )


@pytest.fixture
def e2e_env(tmp_path):
    mock_geo = _MockGeoRouter()
    db_path = tmp_path / "e2e_test.sqlite3"
    app = create_app(
        {
            "TESTING": False,
            "SECRET_KEY": "e2e-browser-secret-key",
            "DATABASE": str(db_path),
            "GEOCODER_URL": mock_geo.url,
            "ROUTE_ENGINE_URL": mock_geo.url,
        }
    )
    _seed_test_db(app)
    live = _LiveFlaskServer(app)
    yield app, db_path, live, mock_geo
    live.close()
    mock_geo.close()


def _attach_watchers(page, page_errors, server_errors, local_404s):
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    def on_response(res):
        if "127.0.0.1" not in res.url:
            return
        if res.status >= 500:
            server_errors.append(f"{res.status} {res.url}")
        elif res.status == 404 and "/favicon.ico" in res.url:
            local_404s.append(res.url)
        elif res.status == 404 and "/static/" in res.url:
            local_404s.append(res.url)

    page.on("response", on_response)


def _assert_clean_page(page):
    body_text = page.locator("body").inner_text().strip()
    assert len(body_text) > 0, f"Blank page on {page.url}"
    for marker in ("{{", "}}", "{%", "%}"):
        assert (
            marker not in body_text
        ), f"Unrendered Jinja marker {marker} on {page.url}"


def _login(page, base, username, password):
    page.goto(f"{base}/login")
    page.fill("input[name='username']", username)
    page.fill("input[name='password']", password)
    page.click("button:has-text('Sign in')")


def test_e2e_auth_and_navigation(e2e_env):
    _app, _db_path, live, _mock_geo = e2e_env
    base = live.url
    page_errors, server_errors, local_404s = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context()
        context.route("**://tile.openstreetmap.org/**", lambda route: route.abort())
        page = context.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)

        for protected in (
            "/",
            "/dashboard",
            "/vehicles",
            "/recommendations",
            "/trips",
            "/favorites",
            "/india-map",
            "/admin",
        ):
            page.goto(f"{base}{protected}")
            assert "/login" in page.url
            _assert_clean_page(page)

        assert page.request.get(f"{base}/static/css/style.css").status == 200

        # Empty form submission & invalid credentials
        page.goto(f"{base}/login")
        page.evaluate("document.querySelector('form').noValidate = true")
        page.click("button:has-text('Sign in')")
        assert "Invalid username or password." in page.content()

        page.fill("input[name='username']", "nonexistent")
        page.fill("input[name='password']", "wrongpassword123")
        page.click("button:has-text('Sign in')")
        assert "Invalid username or password." in page.content()

        # Registration: invalid/empty -> valid -> logout -> duplicate
        page.click("a:has-text('Create an account')")
        assert "/register" in page.url
        page.evaluate("document.querySelector('form').noValidate = true")
        page.click("button:has-text('Register')")
        assert "Use a username of 3" in page.content()

        page.fill("input[name='username']", "driver_new")
        page.fill("input[name='email']", "driver_new@test.local")
        page.fill("input[name='password']", "DriverPass123!")
        page.click("button:has-text('Register')")
        page.wait_for_url(f"{base}/dashboard")
        _assert_clean_page(page)

        # Every driver nav link works
        for label, path in (
            ("Overview", "/dashboard"),
            ("India station map", "/india-map"),
            ("My vehicles", "/vehicles"),
            ("Real road routes", "/recommendations"),
            ("Trip history", "/trips"),
            ("Favorite stations", "/favorites"),
        ):
            page.click(f"aside nav a:has-text('{label}')")
            page.wait_for_url(f"{base}{path}")
            _assert_clean_page(page)

        page.click("button:has-text('Sign out')")
        page.wait_for_url(f"{base}/login")
        assert "/login" in page.goto(f"{base}/vehicles").url

        # Duplicate registration (same email, then same username)
        page.goto(f"{base}/register")
        page.fill("input[name='username']", "driver_new_2")
        page.fill("input[name='email']", "driver_new@test.local")
        page.fill("input[name='password']", "DriverPass123!")
        page.click("button:has-text('Register')")
        assert "already registered" in page.content()

        page.fill("input[name='username']", "driver_new")
        page.fill("input[name='email']", "other_unique@test.local")
        page.fill("input[name='password']", "DriverPass123!")
        page.click("button:has-text('Register')")
        assert "already registered" in page.content()

        # Admin login & admin->driver route guard
        _login(page, base, "opsadmin", "AdminPass123!")
        page.wait_for_url(f"{base}/admin")
        for driver_path in ("/vehicles", "/recommendations", "/trips", "/favorites"):
            assert page.goto(f"{base}{driver_path}").status == 403
        page.click("button:has-text('Sign out')")
        page.wait_for_url(f"{base}/login")

        # Driver role guard & styled error pages
        _login(page, base, "driver_new", "DriverPass123!")
        page.wait_for_url(f"{base}/dashboard")
        for admin_path in (
            "/admin",
            "/admin/stations",
            "/admin/station-reports",
            "/admin/optimization",
            "/admin/energy",
            "/admin/benchmarks",
        ):
            resp = page.goto(f"{base}{admin_path}")
            assert resp.status == 403
            assert "Something needs attention" in page.content()
        assert page.goto(f"{base}/bookings").status == 410
        assert "Something needs attention" in page.content()
        assert page.goto(f"{base}/book/1").status == 410
        assert page.goto(f"{base}/nonexistent-route").status == 404
        assert "Something needs attention" in page.content()

        browser.close()
    assert not page_errors and not server_errors and not local_404s


def test_e2e_admin_user_deactivation_and_deletion(e2e_env):
    _app, _db_path, live, _mock_geo = e2e_env
    base = live.url
    page_errors, server_errors, local_404s = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)

        _login(page, base, "opsadmin", "AdminPass123!")
        page.wait_for_url(f"{base}/admin")
        page.click("aside nav a:has-text('User Management')")
        page.wait_for_url(f"{base}/admin/users")
        _assert_clean_page(page)

        row = page.locator(".user-table tbody tr:has-text('otherdriver')")
        assert "Active" in row.inner_text()
        row.locator("button:has-text('Deactivate')").click()
        assert "Account deactivated." in page.content()
        assert "Deactivated" in row.inner_text()

        login_page = browser.new_page()
        _login(login_page, base, "otherdriver", "OtherPass123!")
        assert "/login" in login_page.url
        assert "Invalid username or password." in login_page.content()

        row.locator("button:has-text('Activate')").click()
        assert "Account activated." in page.content()
        assert "Active" in row.inner_text()

        row.locator("a:has-text('Delete')").click()
        page.wait_for_url(f"{base}/admin/users/*/delete")
        assert "Confirm user deletion" in page.content()
        page.click("button:has-text('Confirm permanent deletion')")
        assert "User account and private data deleted." in page.content()
        assert page.locator(".user-table tbody tr:has-text('otherdriver')").count() == 0
        assert "Current account protected" in page.content()
        _assert_clean_page(page)

        browser.close()
    assert not page_errors and not server_errors and not local_404s


def test_e2e_vehicle_management(e2e_env):
    _app, db_path, live, _mock_geo = e2e_env
    base = live.url
    page_errors, server_errors, local_404s = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)

        _login(page, base, "driver1", "DriverPass123!")
        page.wait_for_url(f"{base}/dashboard")
        page.click("a:has-text('Manage vehicles')")
        page.wait_for_url(f"{base}/vehicles")
        _assert_clean_page(page)

        add_form = page.locator("form.vehicle-profile").first
        assert add_form.locator(".model-select-wrap").is_hidden()

        # Add catalog vehicle
        add_form.locator(".vehicle-brand").select_option("BYD")
        assert not add_form.locator(".model-select-wrap").is_hidden()
        add_form.locator(".vehicle-model").select_option("Atto 3")
        add_form.locator(".capacity-hint").select_option("61")
        assert add_form.locator(".battery-capacity").input_value() == "61"
        add_form.locator("input[name='real_world_wh_per_km']").fill("170")
        add_form.locator("input[name='max_power_kw']").fill("80")
        add_form.locator("input[name='battery_percent']").fill("70")
        add_form.locator("input[name='target_percent']").fill("90")
        add_form.locator("button:has-text('Save vehicle')").click()
        assert "Vehicle saved." in page.content()
        assert "BYD Atto 3" in page.content()

        # Add custom vehicle with decimal values
        add_form = page.locator("form.vehicle-profile").first
        add_form.locator(".vehicle-brand").select_option("Other / not listed")
        add_form.locator(".brand-custom").fill("Custom EV")
        add_form.locator(".model-custom").fill("Roadster X")
        add_form.locator(".battery-capacity").fill("30.5")
        add_form.locator("input[name='real_world_wh_per_km']").fill("150.5")
        add_form.locator("input[name='max_power_kw']").fill("22")
        add_form.locator("input[name='battery_percent']").fill("50.5")
        add_form.locator("input[name='target_percent']").fill("85.5")
        add_form.locator("select[name='connector']").select_option("Type 2")
        add_form.locator("button:has-text('Save vehicle')").click()
        assert "Vehicle saved." in page.content()
        assert "Custom EV Roadster X" in page.content()

        # Edit Custom EV Roadster X
        edit_details = page.locator(
            "details:has(summary:has-text('Custom EV Roadster X'))"
        )
        edit_details.locator("summary").click()
        edit_form = edit_details.locator("form.vehicle-profile")
        edit_form.locator("input[name='battery_percent']").fill("60.5")
        edit_form.locator("button:has-text('Update profile')").click()
        assert "Vehicle profile updated." in page.content()

        con = sqlite3.connect(db_path)
        custom_vid = con.execute(
            "SELECT id FROM vehicles WHERE model='Roadster X'"
        ).fetchone()[0]
        byd_vid = con.execute(
            "SELECT id FROM vehicles WHERE model='Atto 3'"
        ).fetchone()[0]
        other_vid = con.execute(
            "SELECT id FROM vehicles WHERE model='ZS EV'"
        ).fetchone()[0]
        driver1_id = con.execute(
            "SELECT id FROM users WHERE username='driver1'"
        ).fetchone()[0]
        # Attach a saved trip to custom_vid user, and a booking to byd_vid
        con.execute(
            "INSERT INTO trip_plans(user_id,origin,destination,plan_json) VALUES(?,'Hyderabad','Vijayawada',?)",
            (driver1_id, json.dumps({"route_km": 275, "stops": []})),
        )
        station_id = con.execute("SELECT id FROM stations LIMIT 1").fetchone()[0]
        port_id = con.execute("SELECT id FROM charging_ports LIMIT 1").fetchone()[0]
        con.execute(
            "INSERT INTO bookings(user_id,vehicle_id,station_id,port_id,start_utc,end_utc,energy_kwh,cost,status) VALUES(?,?,?,?, '2030-01-01T10:00:00Z','2030-01-01T11:00:00Z',10,150,'completed')",
            (driver1_id, byd_vid, station_id, port_id),
        )
        con.commit()
        con.close()

        csrf = page.locator("input[name='csrf_token']").first.input_value()
        assert (
            page.request.post(
                f"{base}/vehicles/{other_vid}/delete", form={"csrf_token": csrf}
            ).status
            == 404
        )
        assert (
            page.request.post(
                f"{base}/vehicles/999999/delete", form={"csrf_token": csrf}
            ).status
            == 404
        )

        # Vehicle with booking history cannot be deleted
        page.locator(f"form[action='/vehicles/{byd_vid}/delete'] button").click()
        assert "has booking history and cannot be removed" in page.content()
        assert "BYD Atto 3" in page.content()

        # Delete custom vehicle & verify DB + saved trip preserved
        page.locator(f"form[action='/vehicles/{custom_vid}/delete'] button").click()
        assert "Vehicle removed from your garage." in page.content()
        assert "Custom EV Roadster X" not in page.content()
        con = sqlite3.connect(db_path)
        assert (
            con.execute("SELECT 1 FROM vehicles WHERE id=?", (custom_vid,)).fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM trip_plans WHERE user_id=?", (driver1_id,)
            ).fetchone()[0]
            >= 1
        )
        con.close()

        browser.close()
    assert not page_errors and not server_errors and not local_404s


def test_e2e_trip_planning(e2e_env):
    _app, db_path, live, mock_geo = e2e_env
    base = live.url
    page_errors, server_errors, local_404s = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)

        _login(page, base, "driver1", "DriverPass123!")
        page.wait_for_url(f"{base}/dashboard")
        page.click("aside nav a:has-text('Real road routes')")
        page.wait_for_url(f"{base}/recommendations")
        _assert_clean_page(page)

        con = sqlite3.connect(db_path)
        nexon_vid = con.execute(
            "SELECT id FROM vehicles WHERE model='Nexon.ev' AND owner_id=(SELECT id FROM users WHERE username='driver1')"
        ).fetchone()[0]
        comet_vid = con.execute(
            "SELECT id FROM vehicles WHERE model='Comet EV' AND owner_id=(SELECT id FROM users WHERE username='driver1')"
        ).fetchone()[0]
        con.close()

        # 1. Valid trip with CCS Nexon.ev (80% -> reaches Suryapet Fast Hub -> Vijayawada)
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.select_option("select[name='vehicle_id']", str(nexon_vid))
        page.fill("input[name='start_percent']", "80")
        page.fill("input[name='reserve_percent']", "15")
        page.fill("input[name='max_detour_km']", "25")
        page.select_option("select[name='objective']", "lowest_reported_cost")
        page.select_option("select[name='consumption_mode']", "highway")
        # Clear optional extra_consumption_pct to verify empty input doesn't crash
        page.fill("input[name='extra_consumption_pct']", "")
        page.fill("input[name='departure_local']", "2026-12-20T09:00")
        page.click("button:has-text('Compare routes and plan stops')")
        _assert_clean_page(page)
        assert page.locator(".notice.error").count() == 0, page.locator(".notice.error").all_inner_texts()
        assert "275 km" in page.content()
        assert "Suryapet Fast Hub" in page.content()
        assert "Estimated charging cost" in page.content()
        assert page.locator("svg.trip-map polyline").count() == 1
        assert page.locator("svg.soc-chart polyline").count() == 1

        # Share & history & GPX
        page.click("button:has-text('Create share link')")
        page.wait_for_url(f"{base}/trips")
        _assert_clean_page(page)
        share_href = page.locator("a[href*='/shared-trip/']").first.get_attribute(
            "href"
        )
        page.locator("a[href^='/trips/']").first.click()
        _assert_clean_page(page)
        with page.expect_download() as dl_info:
            page.click("a:has-text('Download GPX route')")
        assert dl_info.value.suggested_filename.endswith(".gpx")

        anon_ctx = browser.new_context()
        anon_page = anon_ctx.new_page()
        anon_page.goto(share_href)
        _assert_clean_page(anon_page)
        assert "Suryapet Fast Hub" in anon_page.content()
        anon_ctx.close()

        # 2. Different vehicle (Type 2 MG Comet EV -> selects Kodad AC Point) & round trip & waypoints & avoid_tolls & required/avoided
        con = sqlite3.connect(db_path)
        suryapet_id = con.execute(
            "SELECT id FROM map_stations WHERE source_id='e2e:1'"
        ).fetchone()[0]
        con.close()

        page.goto(f"{base}/recommendations")
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.fill("textarea[name='waypoints']", "Suryapet")
        page.locator("details:has(summary:has-text('Station preferences')) summary").click()
        page.fill("input[name='required_station_ids']", str(suryapet_id))
        page.select_option("select[name='vehicle_id']", str(nexon_vid))
        page.fill("input[name='start_percent']", "85")
        page.fill("input[name='reserve_percent']", "15")
        page.fill("input[name='max_detour_km']", "25")
        page.select_option("select[name='objective']", "fewest_stops")
        page.select_option("select[name='consumption_mode']", "city")
        page.check("input[name='avoid_tolls']")
        page.click("button:has-text('Compare routes and plan stops')")
        _assert_clean_page(page)
        assert "Suryapet Fast Hub" in page.content()
        route_link = page.locator("a:has-text('Open route with stops')").first.get_attribute(
            "href"
        )
        assert route_link.startswith("https://www.google.com/maps/dir/")
        route_params = parse_qs(urlparse(route_link).query)
        assert route_params["origin"] == ["17.44,78.38"]
        assert route_params["destination"] == ["16.506,80.648"]
        assert any("17.14,79.51" in point for point in route_params["waypoints"])
        # Print button should not throw JS errors
        page.evaluate("window.print = () => { window.__printed = true; }")
        page.click("button:has-text('Print itinerary')")
        assert page.evaluate("window.__printed") is True

        # Conflicting required & avoided station IDs
        page.goto(f"{base}/recommendations")
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.locator("details:has(summary:has-text('Station preferences')) summary").click()
        page.fill("input[name='required_station_ids']", str(suryapet_id))
        page.fill("input[name='avoided_station_ids']", str(suryapet_id))
        page.fill("input[name='start_percent']", "85")
        page.click("button:has-text('Compare routes and plan stops')")
        assert "cannot be both required and avoided" in page.content()

        page.goto(f"{base}/recommendations")
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.select_option("select[name='vehicle_id']", str(comet_vid))
        page.fill("input[name='start_percent']", "95")
        page.fill("input[name='reserve_percent']", "10")
        page.fill("input[name='max_detour_km']", "25")
        page.select_option("select[name='objective']", "fastest")
        page.check("input[name='round_trip']")
        page.fill("input[name='return_start_percent']", "95")
        page.click("button:has-text('Compare routes and plan stops')")
        _assert_clean_page(page)
        assert "550 km" in page.content()
        assert "Kodad AC Point" in page.content()

        # 3. Insufficient range
        page.goto(f"{base}/recommendations")
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.select_option("select[name='vehicle_id']", str(nexon_vid))
        page.fill("input[name='start_percent']", "20")
        page.fill("input[name='reserve_percent']", "15")
        page.click("button:has-text('Compare routes and plan stops')")
        assert "No feasible" in page.content()

        # 4. Invalid locations
        page.fill("input[name='origin_address']", "Unknown Place XYZ")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.fill("input[name='start_percent']", "80")
        page.click("button:has-text('Compare routes and plan stops')")
        assert "Could not find an Indian location" in page.content()

        page.fill("input[name='origin_address']", "London")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.fill("input[name='start_percent']", "80")
        page.click("button:has-text('Compare routes and plan stops')")
        assert "did not resolve to a location in India" in page.content()

        # 5. External routing failures
        mock_geo.mode = "error_500"
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.fill("input[name='start_percent']", "80")
        page.click("button:has-text('Compare routes and plan stops')")
        assert "HTTP 500" in page.content()

        mock_geo.mode = "bad_json"
        page.fill("input[name='origin_address']", "Hitech City, Hyderabad")
        page.fill("input[name='destination_address']", "Vijayawada")
        page.fill("input[name='start_percent']", "80")
        page.click("button:has-text('Compare routes and plan stops')")
        assert "invalid data" in page.content()
        mock_geo.mode = "ok"

        browser.close()
    assert not page_errors and not server_errors and not local_404s


def test_e2e_charging_stations_and_large_dataset(e2e_env):
    _app, db_path, live, _mock_geo = e2e_env
    base = live.url
    page_errors, server_errors, local_404s = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(accept_downloads=True)
        # Simulate external map tile loading failure
        context.route("**://*.tile.openstreetmap.org/**", lambda route: route.abort())
        page = context.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)

        _login(page, base, "driver1", "DriverPass123!")
        page.wait_for_url(f"{base}/dashboard")

        page.goto(f"{base}/stations")
        assert "/india-map" in page.url
        _assert_clean_page(page)
        assert "Suryapet Fast Hub" in page.content()
        page.wait_for_function(
            "document.querySelector('#station-map-status').textContent.includes('4 of 4')"
        )
        assert page.locator(".leaflet-control-zoom-in").count() == 1

        canvas = page.locator("#station-map-canvas")
        initial_zoom = int(page.locator("#station-map").get_attribute("data-zoom"))
        page.locator(".leaflet-control-zoom-in").click()
        page.wait_for_function(
            "(zoom) => Number(document.querySelector('#station-map').dataset.zoom) > zoom",
            arg=initial_zoom,
        )
        button_zoom = int(page.locator("#station-map").get_attribute("data-zoom"))
        canvas_box = canvas.bounding_box()
        assert canvas_box
        page.mouse.move(
            canvas_box["x"] + canvas_box["width"] / 2,
            canvas_box["y"] + canvas_box["height"] / 2,
        )
        page.mouse.wheel(0, -400)
        page.wait_for_function(
            "(zoom) => Number(document.querySelector('#station-map').dataset.zoom) > zoom",
            arg=button_zoom,
        )
        before_pan = page.locator("#station-map").get_attribute("data-center")
        page.mouse.move(
            canvas_box["x"] + canvas_box["width"] / 2,
            canvas_box["y"] + canvas_box["height"] / 2,
        )
        page.mouse.down()
        page.mouse.move(
            canvas_box["x"] + canvas_box["width"] / 2 + 90,
            canvas_box["y"] + canvas_box["height"] / 2 + 25,
            steps=5,
        )
        page.mouse.up()
        page.wait_for_function(
            "(center) => document.querySelector('#station-map').dataset.center !== center",
            arg=before_pan,
        )
        page.click("#reset-station-map")
        page.wait_for_function(
            "() => document.querySelector('#station-map').dataset.zoom === '5'"
        )
        reset_center = page.locator("#station-map").get_attribute("data-center")
        reset_lat, reset_lon = (float(value) for value in reset_center.split(","))
        assert abs(reset_lat - 22.9) < 0.1 and abs(reset_lon - 79.5) < 0.1

        # Filter by state, search text, connector, min_power, and favorites
        page.select_option("select[name='state']", "Telangana")
        page.fill("input[name='q']", "Suryapet")
        page.fill("input[name='connector']", "CCS")
        page.fill("input[name='min_power']", "50")
        page.click("button:has-text('Filter stations')")
        assert "Suryapet Fast Hub" in page.content()
        assert "Kodad AC Point" not in page.content()
        page.wait_for_function(
            "document.querySelector('#station-map-status').textContent.includes('1 of 1')"
        )
        page.locator(".station-marker").click()
        assert page.locator(".station-popup").inner_text().find("Suryapet Fast Hub") >= 0
        assert "Availability: Unknown" in page.locator(".station-popup").inner_text()
        station_navigation = page.locator(".station-navigation").get_attribute("href")
        station_params = parse_qs(urlparse(station_navigation).query)
        assert station_params["query"] == ["17.14,79.51"]

        # Unknown station detail returns 404
        assert page.goto(f"{base}/india-stations/999999").status == 404
        assert "Something needs attention" in page.content()

        # Missing station info
        page.goto(f"{base}/india-map")
        page.click("a:has-text('Missing Info Charger')")
        _assert_clean_page(page)
        assert "Not reported" in page.content()

        # Report correction
        page.goto(f"{base}/india-map")
        page.click("a:has-text('Suryapet Fast Hub')")
        _assert_clean_page(page)
        page.fill("input[name='power_kw']", "120")
        page.fill("textarea[name='note']", "Upgraded to 120 kW charger")
        page.click("button:has-text('Submit for review')")
        assert "queued for admin review" in page.content()

        # Favorites add & remove (stays on /favorites when removed there!)
        page.goto(f"{base}/india-map")
        page.locator("tr:has-text('Suryapet Fast Hub') button:has-text('Favorite')").click()
        assert "Station saved to favorites." in page.content()
        page.click("aside nav a:has-text('Favorite stations')")
        page.wait_for_url(f"{base}/favorites")
        assert "Suryapet Fast Hub" in page.content()
        page.locator("button:has-text('Remove')").first.click()
        assert page.url.endswith("/favorites")
        assert "Station removed from favorites." in page.content()

        # CSV export
        page.goto(f"{base}/india-map")
        with page.expect_download() as csv_dl:
            page.click("a:has-text('Download CSV')")
        csv_text = open(csv_dl.value.path(), encoding="utf-8").read()
        assert "'=HYPERLINK" in csv_text

        mobile_context = browser.new_context(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
        )
        mobile_context.route(
            "**://*.tile.openstreetmap.org/**", lambda route: route.abort()
        )
        mobile_page = mobile_context.new_page()
        _login(mobile_page, base, "driver1", "DriverPass123!")
        mobile_page.wait_for_url(f"{base}/dashboard")
        mobile_page.goto(f"{base}/india-map")
        mobile_page.wait_for_function(
            "document.querySelector('#station-map-status').textContent.includes('of 4 stations')"
        )
        mobile_map = mobile_page.locator("#station-map-canvas").bounding_box()
        assert mobile_map and mobile_map["width"] >= 280 and mobile_map["height"] >= 350
        assert mobile_page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )
        mobile_page.locator(".leaflet-control-zoom-in").click()
        mobile_page.wait_for_function(
            "() => Number(document.querySelector('#station-map').dataset.zoom) > 5"
        )
        mobile_context.close()

        # Large dataset (30,000 stations matching full India snapshot scale) + pagination clamping
        con = sqlite3.connect(db_path)
        con.executemany(
            "INSERT INTO map_stations(source_id,name,state,city,latitude,longitude,connectors_text,max_power_kw,data_sources) VALUES(?,?,?,?,?,?,?,?,?)",
            [
                (
                    f"bulk:{i}",
                    f"Bulk Station {i}",
                    "Maharashtra" if i % 2 == 0 else "Tamil Nadu",
                    "Pune" if i % 2 == 0 else "Chennai",
                    12.0 + (i % 150) * 0.1,
                    72.0 + (i % 150) * 0.1,
                    "CCS2@60kW",
                    60,
                    "BulkSeed",
                )
                for i in range(30000)
            ],
        )
        con.commit()
        con.close()

        t0 = time.monotonic()
        page.goto(f"{base}/india-map")
        page.wait_for_load_state("load")
        elapsed = time.monotonic() - t0
        _assert_clean_page(page)
        assert "30,004 mapped locations" in page.content()
        assert elapsed < 15.0
        page.wait_for_function(
            "document.querySelector('#station-map-status').textContent.includes('area clusters representing')"
        )
        cluster_status = page.locator("#station-map-status").inner_text()
        assert "stations." in cluster_status and "Showing " in cluster_status
        assert page.locator(".server-station-cluster").count() < 2000

        # Pagination Next & out-of-range page clamping
        with page.expect_navigation():
            page.click("a:has-text('Next')")
        page.wait_for_load_state("load")
        assert "Page 2 of" in page.content()
        page.goto(f"{base}/india-map?page=99999")
        page.wait_for_load_state("load")
        assert "Page 601 of 601" in page.content()

        browser.close()
    assert not page_errors and not server_errors and not local_404s


def test_e2e_station_popups_survive_refreshes_and_switch_markers(e2e_env):
    _app, db_path, live, _mock_geo = e2e_env
    base = live.url
    con = sqlite3.connect(db_path)
    con.executemany(
        "INSERT INTO map_stations(source_id,name,state,city,latitude,longitude,connectors_text,max_power_kw,data_sources) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        [
            (
                "popup:one",
                "Popup Station One",
                "Telangana",
                "Test City",
                22.9,
                79.485,
                "CCS2",
                60,
                "Browser test",
            ),
            (
                "popup:two",
                "Popup Station Two",
                "Telangana",
                "Test City",
                22.9,
                79.515,
                "Type 2",
                22,
                "Browser test",
            ),
        ],
    )
    con.commit()
    con.close()

    page_errors, server_errors, local_404s = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)
        _login(page, base, "driver1", "DriverPass123!")
        page.wait_for_url(f"{base}/dashboard")
        page.goto(f"{base}/india-map?q=Popup")
        page.wait_for_function(
            "document.querySelector('#station-map-status').textContent.includes('2 of 2 stations')"
        )

        for _ in range(9):
            with page.expect_response(
                lambda response: "/india-map/stations?" in response.url
            ):
                page.locator(".leaflet-control-zoom-in").click()
        page.wait_for_function(
            "document.querySelectorAll('.station-marker').length === 2"
        )

        first = page.locator(".station-marker[title='Popup Station One']")
        second = page.locator(".station-marker[title='Popup Station Two']")
        first.click()
        page.wait_for_function(
            "document.querySelector('.station-popup h3')?.textContent === 'Popup Station One'"
        )
        page.locator(".station-popup h3").click()
        assert page.locator(".leaflet-popup").count() == 1

        second.click()
        page.wait_for_function(
            "document.querySelector('.station-popup h3')?.textContent === 'Popup Station Two'"
        )
        assert page.locator(".leaflet-popup").count() == 1

        for _ in range(3):
            expected_zoom = (
                int(page.locator("#station-map").get_attribute("data-zoom")) + 1
            )
            page.locator("#station-map-status").evaluate(
                "(element) => { element.textContent = 'Awaiting map refresh'; }"
            )
            with page.expect_response(
                lambda response: (
                    "/india-map/stations?" in response.url
                    and f"zoom={expected_zoom}" in response.url
                )
            ) as station_response:
                page.locator(".leaflet-control-zoom-in").click()
            data = station_response.value.json()
            page.wait_for_function(
                "() => { const status = document.querySelector('#station-map-status').textContent; return status !== 'Awaiting map refresh' && !status.includes('Loading stations'); }",
                timeout=5000,
            )
            actual_status = page.locator("#station-map-status").inner_text()
            if data["total"] == 0:
                assert actual_status.startswith("No stations match")
            else:
                status = f"Showing {len(data['stations'])} of {data['total']} stations"
                assert status in actual_status, (actual_status, page_errors)
            page.wait_for_function(
                "document.querySelector('.station-popup h3')?.textContent === 'Popup Station Two'"
            )
            assert page.locator(".leaflet-popup").count() == 1
            assert (
                page.locator(".station-marker[title='Popup Station One']").count() <= 1
            )
            assert (
                page.locator(".station-marker[title='Popup Station Two']").count() <= 1
            )

        browser.close()
    assert not page_errors and not server_errors and not local_404s


def test_e2e_admin_dashboard_and_tools(e2e_env):
    _app, db_path, live, _mock_geo = e2e_env
    base = live.url
    page_errors, server_errors, local_404s = [], [], []

    # Queue two driver reports (one to approve, one to reject)
    con = sqlite3.connect(db_path)
    sid = con.execute("SELECT id FROM map_stations WHERE source_id='e2e:1'").fetchone()[0]
    uid = con.execute("SELECT id FROM users WHERE username='driver1'").fetchone()[0]
    con.execute(
        "INSERT INTO station_reports(station_id,reporter_id,report_json,note) VALUES(?,?,?,?)",
        (sid, uid, json.dumps({"max_power_kw": 120}), "Driver upgrade note"),
    )
    con.execute(
        "INSERT INTO station_reports(station_id,reporter_id,report_json,note) VALUES(?,?,?,?)",
        (sid, uid, json.dumps({"max_power_kw": 999}), "Rejected note"),
    )
    con.commit()
    con.close()

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        _attach_watchers(page, page_errors, server_errors, local_404s)

        _login(page, base, "opsadmin", "AdminPass123!")
        page.wait_for_url(f"{base}/admin")
        _assert_clean_page(page)
        assert "Charging data operations" in page.content()

        # Station data review: approve & reject reports, verify empty-pending + reviewed section
        page.click("aside nav a:has-text('Station data review')")
        page.wait_for_url(f"{base}/admin/station-reports")
        _assert_clean_page(page)
        assert "Driver upgrade note" in page.content()
        page.locator("div.panel:has-text('Driver upgrade note') button:has-text('Approve data corrections')").click()
        assert "Station report approved." in page.content()
        page.locator("div.panel:has-text('Rejected note') button:has-text('Reject')").click()
        assert "Station report rejected." in page.content()
        assert "No pending driver corrections." in page.content()
        assert "Reviewed corrections" in page.content()

        # Private network setup (/admin/stations): add, edit, delete, invalid IDs
        page.click("aside nav a:has-text('Private network setup')")
        page.wait_for_url(f"{base}/admin/stations")
        _assert_clean_page(page)
        add_st = page.locator("section.panel:has(h2:has-text('Add a station')) form")
        add_st.locator("input[name='name']").fill("E2E Admin Station")
        add_st.locator("input[name='location']").fill("Hyderabad Lab")
        add_st.locator("select[name='connector']").select_option("CCS")
        add_st.locator("input[name='power_kw']").fill("60")
        add_st.locator("input[name='price_kwh']").fill("14.5")
        add_st.locator("input[name='ports']").fill("3")
        add_st.locator("button:has-text('Create station')").click()
        assert "Station and ports created." in page.content()
        assert "E2E Admin Station" in page.content()

        row = page.locator(".manage-row:has-text('E2E Admin Station')")
        row.locator("input[name='name']").fill("E2E Admin Station Updated")
        row.locator("select[name='connector']").select_option("Type 2")
        row.locator("select[name='status']").select_option("maintenance")
        row.locator("button:has-text('Save')").click()
        assert "Station updated." in page.content()
        assert "E2E Admin Station Updated" in page.content()

        # Invalid station ID returns 404 for both delete and update
        csrf = page.locator("input[name='csrf_token']").first.input_value()
        assert (
            page.request.post(
                f"{base}/admin/stations/999999/delete", form={"csrf_token": csrf}
            ).status
            == 404
        )
        assert (
            page.request.post(
                f"{base}/admin/stations/999999/update",
                form={
                    "csrf_token": csrf,
                    "name": "X",
                    "location": "Y",
                    "connector": "CCS",
                    "power_kw": "50",
                    "price_kwh": "10",
                    "status": "active",
                },
            ).status
            == 404
        )

        row = page.locator(".manage-row:has-text('E2E Admin Station Updated')")
        row.locator("button:has-text('Delete')").click()
        assert "Station deleted." in page.content()

        # Optimization, Energy, Benchmarks
        page.click("aside nav a:has-text('Simulation optimizer')")
        page.wait_for_url(f"{base}/admin/optimization")
        _assert_clean_page(page)
        page.click("button:has-text('Run allocation')")
        assert "Assigned" in page.content()

        page.click("aside nav a:has-text('Energy simulation')")
        page.wait_for_url(f"{base}/admin/energy")
        _assert_clean_page(page)
        page.click("button:has-text('Run energy schedule')")
        assert "Price-priority cost" in page.content()

        page.click("aside nav a:has-text('Algorithm lab')")
        page.wait_for_url(f"{base}/admin/benchmarks")
        _assert_clean_page(page)
        assert "dijkstra" in page.content()
        assert "astar" in page.content()

        # Benchmarks with empty road_nodes should flash friendly message, not IndexError
        con = sqlite3.connect(db_path)
        con.execute("DELETE FROM road_edges")
        con.execute("DELETE FROM road_nodes")
        con.commit()
        con.close()
        page.goto(f"{base}/admin/benchmarks")
        assert "Seed the synthetic road network first" in page.content()

        browser.close()
    assert not page_errors and not server_errors and not local_404s
