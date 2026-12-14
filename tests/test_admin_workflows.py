import re

from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db


def csrf(client, path):
    page = client.get(path)
    return re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()


def test_admin_station_create_edit_delete_and_bad_ids(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "admin-workflow-secret",
            "DATABASE": str(tmp_path / "admin-workflow.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('admin','admin@example.test',?,'admin')",
            (generate_password_hash("long-password-123"),),
        )
        db.execute("INSERT INTO road_nodes(id,x,y) VALUES(1,10,20)")
    client = app.test_client()
    assert client.get("/admin").status_code == 302
    token = csrf(client, "/login")
    assert (
        client.post(
            "/login",
            data={
                "csrf_token": token,
                "username": "admin",
                "password": "long-password-123",
            },
        ).status_code
        == 302
    )
    token = csrf(client, "/admin/stations")
    created = client.post(
        "/admin/stations",
        data={
            "csrf_token": token,
            "name": "Test Charge",
            "location": "Test Area",
            "node_id": "1",
            "x": "10",
            "y": "20",
            "connector": "CCS",
            "power_kw": "100",
            "price_kwh": "12.5",
            "ports": "2",
        },
    )
    assert created.status_code == 200 and b"Test Charge" in created.data
    with app.app_context():
        db = get_db()
        station_id = db.execute(
            "SELECT id FROM stations WHERE name='Test Charge'"
        ).fetchone()[0]
        assert (
            db.execute(
                "SELECT COUNT(*) FROM charging_ports WHERE station_id=?", (station_id,)
            ).fetchone()[0]
            == 2
        )
    updated = client.post(
        f"/admin/stations/{station_id}/update",
        data={
            "csrf_token": csrf(client, "/admin/stations"),
            "name": "Renamed Charge",
            "location": "New Area",
            "connector": "Type 2",
            "power_kw": "75",
            "price_kwh": "9.5",
            "status": "maintenance",
        },
    )
    assert updated.status_code == 302
    with app.app_context():
        db = get_db()
        row = db.execute(
            "SELECT name,status FROM stations WHERE id=?", (station_id,)
        ).fetchone()
        port = db.execute(
            "SELECT connector,power_kw FROM charging_ports WHERE station_id=? ORDER BY id LIMIT 1",
            (station_id,),
        ).fetchone()
        assert tuple(row) == ("Renamed Charge", "maintenance")
        assert tuple(port) == ("Type 2", 75)
    assert (
        client.post(
            "/admin/stations/99999/update",
            data={
                "csrf_token": csrf(client, "/admin/stations"),
                "name": "Missing",
                "location": "Missing",
                "connector": "CCS",
                "power_kw": "50",
                "price_kwh": "1",
                "status": "active",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/admin/stations/99999/delete",
            data={"csrf_token": csrf(client, "/admin/stations")},
        ).status_code
        == 404
    )
    deleted = client.post(
        f"/admin/stations/{station_id}/delete",
        data={"csrf_token": csrf(client, "/admin/stations")},
    )
    assert deleted.status_code == 302
    with app.app_context():
        db = get_db()
        assert (
            db.execute("SELECT 1 FROM stations WHERE id=?", (station_id,)).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM charging_ports WHERE station_id=?", (station_id,)
            ).fetchone()[0]
            == 0
        )
