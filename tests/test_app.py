import json
import re

import pytest
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db


def _csrf(client, path):
    page = client.get(path)
    return re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()


def _client_with_users(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "vehicle-test-secret",
            "DATABASE": str(tmp_path / "vehicles.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        password = generate_password_hash("long-password-123")
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('owner','owner@example.test',?,'driver')",
            (password,),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('other','other@example.test',?,'driver')",
            (password,),
        )
        db.execute(
            "INSERT INTO vehicles(id,owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(1,1,'Owner EV',60,70,80,100,'CCS')"
        )
    client = app.test_client()
    token = _csrf(client, "/login")
    assert (
        client.post(
            "/login",
            data={
                "csrf_token": token,
                "username": "owner",
                "password": "long-password-123",
            },
        ).status_code
        == 302
    )
    return app, client


def test_registration_and_role_guard(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": str(tmp_path / "test.sqlite3"),
        }
    )
    client = app.test_client()
    page = client.get("/register")
    import re

    csrf = re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()
    response = client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "username": "driver1",
            "email": "driver@example.test",
            "password": "long-password-123",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200 and b"Your charging overview" in response.data
    assert client.get("/admin").status_code == 403


def test_registration_rejects_empty_fields_and_duplicate_email(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": str(tmp_path / "registration-validation.sqlite3"),
        }
    )
    client = app.test_client()
    token = _csrf(client, "/register")
    invalid = client.post(
        "/register",
        data={"csrf_token": token, "username": "", "email": "", "password": ""},
        follow_redirects=True,
    )
    assert invalid.status_code == 200 and b"Use a username" in invalid.data
    token = _csrf(client, "/register")
    first = client.post(
        "/register",
        data={
            "csrf_token": token,
            "username": "first-user",
            "email": "same@example.test",
            "password": "long-password-123",
        },
    )
    assert first.status_code == 302
    client.post("/logout", data={"csrf_token": _csrf(client, "/login")})
    token = _csrf(client, "/register")
    duplicate = client.post(
        "/register",
        data={
            "csrf_token": token,
            "username": "second-user",
            "email": "same@example.test",
            "password": "long-password-456",
        },
        follow_redirects=True,
    )
    assert duplicate.status_code == 200 and b"already registered" in duplicate.data
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_logout_clears_session_and_protected_pages_require_login(tmp_path):
    app, client = _client_with_users(tmp_path)
    assert client.get("/vehicles").status_code == 200
    assert (
        client.post(
            "/logout", data={"csrf_token": _csrf(client, "/vehicles")}
        ).status_code
        == 302
    )
    assert client.get("/vehicles").status_code == 302


def test_post_requires_csrf(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": str(tmp_path / "csrf.sqlite3"),
        }
    )
    assert app.test_client().post("/login", data={}).status_code == 400


def test_driver_cannot_access_admin_routes_and_bookings_are_explicitly_retired(
    tmp_path,
):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": str(tmp_path / "roles.sqlite3"),
        }
    )
    client = app.test_client()
    page = client.get("/register")
    csrf = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert (
        client.post(
            "/register",
            data={
                "csrf_token": csrf,
                "username": "role-driver",
                "email": "role@example.test",
                "password": "long-password-123",
            },
        ).status_code
        == 302
    )
    for path in (
        "/admin",
        "/admin/stations",
        "/admin/station-reports",
        "/admin/optimization",
        "/admin/energy",
        "/admin/benchmarks",
    ):
        assert client.get(path).status_code == 403
    assert client.get("/bookings").status_code == 410
    assert client.get("/book/1").status_code == 410


def test_admin_role_is_rechecked_after_login(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": str(tmp_path / "role-refresh.sqlite3"),
        }
    )
    with app.app_context():
        get_db().execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('change-role','change@example.test',?,'admin')",
            (generate_password_hash("long-password-123"),),
        )
    client = app.test_client()
    page = client.get("/login")
    csrf = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert (
        client.post(
            "/login",
            data={
                "csrf_token": csrf,
                "username": "change-role",
                "password": "long-password-123",
            },
        ).status_code
        == 302
    )
    assert client.get("/admin").status_code == 200
    with app.app_context():
        get_db().execute("UPDATE users SET role='driver' WHERE username='change-role'")
    assert client.get("/admin").status_code == 403


def test_driver_can_remove_owned_vehicle_and_saved_trip_is_preserved(tmp_path):
    app, client = _client_with_users(tmp_path)
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO trip_plans(user_id,origin,destination,plan_json) VALUES(1,'Origin','Destination',?)",
            (json.dumps({"route_km": 42, "stops": []}),),
        )
    garage = client.get("/vehicles")
    assert b"Remove vehicle" in garage.data
    token = _csrf(client, "/vehicles")
    response = client.post(
        "/vehicles/1/delete", data={"csrf_token": token}, follow_redirects=True
    )
    assert (
        response.status_code == 200
        and b"Vehicle removed from your garage" in response.data
    )
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT 1 FROM vehicles WHERE id=1").fetchone() is None
        assert tuple(
            db.execute(
                "SELECT origin,destination FROM trip_plans WHERE user_id=1"
            ).fetchone()
        ) == ("Origin", "Destination")
    assert b"Owner EV" not in client.get("/vehicles").data


@pytest.mark.parametrize("vehicle_id", [999, 2])
def test_driver_cannot_remove_unknown_or_another_users_vehicle(tmp_path, vehicle_id):
    app, client = _client_with_users(tmp_path)
    if vehicle_id == 2:
        with app.app_context():
            get_db().execute(
                "INSERT INTO vehicles(id,owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(2,2,'Other EV',50,50,80,50,'CCS')"
            )
    token = _csrf(client, "/vehicles")
    assert (
        client.post(
            f"/vehicles/{vehicle_id}/delete", data={"csrf_token": token}
        ).status_code
        == 404
    )
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM vehicles").fetchone()[0] == (
            2 if vehicle_id == 2 else 1
        )


def test_vehicle_with_booking_history_is_not_deleted(tmp_path):
    app, client = _client_with_users(tmp_path)
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO road_nodes(id,x,y) VALUES(1,0,0)")
        db.execute(
            "INSERT INTO stations(id,name,location,node_id,x,y,power_kw,price_kwh,connectors) VALUES(1,'Station','Area',1,0,0,50,10,'CCS')"
        )
        db.execute(
            "INSERT INTO charging_ports(id,station_id,port_number,power_kw,connector) VALUES(1,1,1,50,'CCS')"
        )
        db.execute(
            "INSERT INTO bookings(user_id,vehicle_id,station_id,port_id,start_utc,end_utc,energy_kwh,cost,status) VALUES(1,1,1,1,'2030-01-01T10:00:00Z','2030-01-01T11:00:00Z',10,100,'cancelled')"
        )
    token = _csrf(client, "/vehicles")
    response = client.post(
        "/vehicles/1/delete", data={"csrf_token": token}, follow_redirects=True
    )
    assert (
        response.status_code == 200
        and b"has booking history and cannot be removed" in response.data
    )
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT 1 FROM vehicles WHERE id=1").fetchone() is not None
        assert (
            db.execute("SELECT COUNT(*) FROM bookings WHERE vehicle_id=1").fetchone()[0]
            == 1
        )


def test_driver_cannot_update_another_users_vehicle(tmp_path):
    app, client = _client_with_users(tmp_path)
    with app.app_context():
        get_db().execute(
            "INSERT INTO vehicles(id,owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(2,2,'Other EV',50,50,80,50,'CCS')"
        )
    token = _csrf(client, "/vehicles")
    response = client.post(
        "/vehicles/2/update",
        data={
            "csrf_token": token,
            "brand": "Other / not listed",
            "brand_custom": "Other",
            "model_custom": "Other EV",
            "battery_kwh": "50",
            "battery_percent": "50",
            "target_percent": "80",
            "max_power_kw": "50",
            "connector": "CCS",
            "real_world_wh_per_km": "180",
        },
    )
    assert response.status_code == 404
    with app.app_context():
        assert (
            get_db().execute("SELECT model FROM vehicles WHERE id=2").fetchone()[0]
            == "Other EV"
        )


def test_driver_can_edit_owned_vehicle_and_changes_persist(tmp_path):
    app, client = _client_with_users(tmp_path)
    response = client.post(
        "/vehicles/1/update",
        data={
            "csrf_token": _csrf(client, "/vehicles"),
            "brand": "Other / not listed",
            "brand_custom": "Updated Motors",
            "model_custom": "Updated EV",
            "battery_kwh": "72",
            "battery_percent": "65",
            "target_percent": "90",
            "max_power_kw": "150",
            "connector": "CCS",
            "real_world_wh_per_km": "165",
            "battery_health_pct": "95",
            "city_wh_per_km": "180",
            "highway_wh_per_km": "210",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200 and b"Updated EV" in response.data
    with app.app_context():
        row = (
            get_db()
            .execute(
                "SELECT brand,model,battery_kwh,battery_percent,target_percent,max_power_kw,real_world_wh_per_km,battery_health_pct FROM vehicles WHERE id=1"
            )
            .fetchone()
        )
        assert tuple(row) == ("Updated Motors", "Updated EV", 72, 65, 90, 150, 165, 95)


def test_recommendation_form_requires_driver_to_confirm_current_charge(tmp_path):
    _app, client = _client_with_users(tmp_path)
    page = client.get("/recommendations")
    assert page.status_code == 200
    assert (
        b'name="start_percent" min="1" max="100" placeholder="Enter current charge" required'
        in page.data
    )
