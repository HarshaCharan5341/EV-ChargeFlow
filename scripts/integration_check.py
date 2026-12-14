"""Exercise India station discovery, operator hand-off, and admin workflows."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from seed_database import seed  # noqa: E402
from werkzeug.security import generate_password_hash

from chargeflow import create_app  # noqa: E402
from chargeflow.services import trip_planner  # noqa: E402
from database import get_db  # noqa: E402

dbfile = Path(".integration.sqlite3")
for suffix in ("", "-wal", "-shm"):
    Path(str(dbfile) + suffix).unlink(missing_ok=True)
seed(reset=True, database=str(dbfile))
app = create_app(
    {"TESTING": True, "SECRET_KEY": "integration-test", "DATABASE": str(dbfile)}
)


def csrf(client, path):
    page = client.get(path)
    return page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]


driver = app.test_client()
token = csrf(driver, "/register")
assert (
    driver.post(
        "/register",
        data={
            "csrf_token": token,
            "username": "journey-driver",
            "email": "journey@example.test",
            "password": "integration-password",
        },
    ).status_code
    == 302
)
token = csrf(driver, "/vehicles")
assert (
    driver.post(
        "/vehicles",
        data={
            "csrf_token": token,
            "brand": "Other / not listed",
            "brand_custom": "Integration Motors",
            "model_custom": "Test EV",
            "battery_kwh": "64",
            "battery_percent": "25",
            "target_percent": "80",
            "max_power_kw": "100",
            "connector": "CCS",
            "real_world_wh_per_km": "180",
        },
    ).status_code
    == 200
)
with app.app_context():
    db = get_db()
    db.execute(
        "INSERT INTO map_stations(source_id,name,operator,city,latitude,longitude,connectors_text,max_power_kw,pricing,source_url,data_sources) VALUES('integration:1','Integration Charger','Example Charge','Hyderabad',17.4,78.5,'CCS2@50kW',50,'Rs 20/kWh','https://operator.example/charge','integration fixture')"
    )


def fake_geocode(address, _base_url=None):
    if "hitech" in address.casefold():
        return {"label": "Hitech City, Hyderabad", "longitude": 78.0, "latitude": 17.4}
    return {"label": "Vijayawada", "longitude": 79.0, "latitude": 17.4}


def fake_road_route(
    origin, destination, _base_url=None, waypoints=None, avoid_tolls=False
):
    route = {
        "distance_m": 400_000,
        "duration_s": 14_400,
        "coordinates": [origin, *list(waypoints or []), destination],
    }
    return {**route, "alternatives": [route], "toll_avoidance_applied": avoid_tolls}


def fake_road_matrix(points, _base_url=None, avoid_tolls=False):
    positions = [(point[0] - 78.0) * 400_000 for point in points]
    distances = [[abs(a - b) for b in positions] for a in positions]
    durations = [[distance / 1000 * 60 for distance in row] for row in distances]
    return distances, durations, avoid_tolls


trip_planner.geocode_india = fake_geocode
trip_planner.road_route = fake_road_route
trip_planner.road_matrix = fake_road_matrix
with app.app_context():
    vehicle_id = (
        get_db()
        .execute(
            "SELECT id FROM vehicles WHERE owner_id=(SELECT id FROM users WHERE username='journey-driver') ORDER BY id DESC LIMIT 1"
        )
        .fetchone()[0]
    )
token = csrf(driver, "/recommendations")
response = driver.post(
    "/recommendations",
    data={
        "csrf_token": token,
        "origin_address": "Hitech City, Hyderabad",
        "destination_address": "Vijayawada",
        "vehicle_id": str(vehicle_id),
        "start_percent": "80",
        "reserve_percent": "15",
        "max_detour_km": "20",
    },
)
assert (
    response.status_code == 200
    and b"Hyderabad" in response.data
    and b"400 km" in response.data
    and b"Drive + charge" in response.data
    and b"Integration Charger" in response.data
)
with app.app_context():
    station_id = (
        get_db()
        .execute("SELECT id FROM map_stations WHERE source_id='integration:1'")
        .fetchone()[0]
    )
assert b"Continue to operator" in driver.get(f"/india-stations/{station_id}").data
assert driver.get("/book/1").status_code == 410
assert driver.get("/bookings").status_code == 410

with app.app_context():
    get_db().execute(
        "INSERT INTO users(username,email,password_hash,role) VALUES('ops-admin','ops@example.test',?,'admin')",
        (generate_password_hash("integration-admin-password"),),
    )
admin = app.test_client()
token = csrf(admin, "/login")
assert (
    admin.post(
        "/login",
        data={
            "csrf_token": token,
            "username": "ops-admin",
            "password": "integration-admin-password",
        },
    ).status_code
    == 302
)
token = csrf(admin, "/admin/stations")
assert (
    admin.post(
        "/admin/stations",
        data={
            "csrf_token": token,
            "name": "Ops Test Station",
            "location": "Test Area",
            "node_id": "0",
            "x": "1",
            "y": "1",
            "connector": "CCS",
            "power_kw": "50",
            "price_kwh": "12",
            "ports": "2",
        },
    ).status_code
    == 200
)
with app.app_context():
    station_id = (
        get_db()
        .execute("SELECT id FROM stations WHERE name='Ops Test Station'")
        .fetchone()[0]
    )
token = csrf(admin, "/admin/stations")
assert (
    admin.post(
        f"/admin/stations/{station_id}/update",
        data={
            "csrf_token": token,
            "name": "Ops Test Station Updated",
            "location": "Test Area Updated",
            "connector": "CCS",
            "power_kw": "75",
            "price_kwh": "11.5",
            "status": "active",
        },
    ).status_code
    == 302
)
token = csrf(admin, "/admin/optimization")
optimized = admin.post(
    "/admin/optimization", data={"csrf_token": token}, follow_redirects=True
)
assert optimized.status_code == 200 and b"Assigned" in optimized.data
token = csrf(admin, "/admin/energy")
energy = admin.post("/admin/energy", data={"csrf_token": token}, follow_redirects=True)
assert energy.status_code == 200 and b"Price-priority cost" in energy.data
print(
    "Driver: register -> vehicle -> optimized address-based trip planning and operator hand-off passed."
)
print("Admin: login -> station management -> assignment and energy simulation passed.")
for suffix in ("", "-wal", "-shm"):
    Path(str(dbfile) + suffix).unlink(missing_ok=True)
