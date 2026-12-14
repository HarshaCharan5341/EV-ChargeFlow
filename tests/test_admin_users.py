import re
from datetime import datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db


def _csrf(client, path):
    page = client.get(path)
    return re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()


@pytest.fixture
def user_management(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "user-management-test-secret",
            "DATABASE": str(tmp_path / "user-management.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        password_hash = generate_password_hash("test-user-password")
        db.execute(
            "INSERT INTO users(username,email,password_hash,role,created_at) VALUES(?,?,?,'admin','2000-01-01 00:00:00')",
            ("users-admin", "users-admin@example.test", password_hash),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role,created_at) VALUES(?,?,?,'driver','2000-01-01 00:00:00')",
            ("regular-driver", "regular@example.test", password_hash),
        )
        columns = {
            row["name"] for row in db.execute("PRAGMA table_info(users)").fetchall()
        }
        assert "created_at" in columns
        assert "is_active" in columns
    admin = app.test_client()
    assert (
        admin.post(
            "/login",
            data={
                "csrf_token": _csrf(admin, "/login"),
                "username": "users-admin",
                "password": "test-user-password",
            },
        ).status_code
        == 302
    )
    driver = app.test_client()
    assert (
        driver.post(
            "/login",
            data={
                "csrf_token": _csrf(driver, "/login"),
                "username": "regular-driver",
                "password": "test-user-password",
            },
        ).status_code
        == 302
    )
    return app, admin, driver


def test_admin_can_view_users_and_password_hashes_are_not_exposed(user_management):
    app, admin, _driver = user_management
    response = admin.get("/admin/users")

    assert response.status_code == 200
    assert b"User Management" in response.data
    assert b"users-admin@example.test" in response.data
    assert b"regular@example.test" in response.data
    assert b"password_hash" not in response.data
    assert b"Account status" in response.data
    assert b"Active" in response.data
    with app.app_context():
        password_hash = (
            get_db()
            .execute("SELECT password_hash FROM users WHERE username='users-admin'")
            .fetchone()["password_hash"]
        )
    assert password_hash.encode() not in response.data


def test_non_admin_and_unauthenticated_users_are_denied(user_management):
    _app, admin, driver = user_management
    assert driver.get("/admin/users").status_code == 403
    assert (
        admin.post(
            "/logout", data={"csrf_token": _csrf(admin, "/admin/users")}
        ).status_code
        == 302
    )
    response = admin.get("/admin/users")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_registration_statistics_count_total_today_and_last_seven_days(
    user_management,
):
    app, admin, _driver = user_management
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d %H:%M:%S")
    six_days_ago = (now - timedelta(days=6)).strftime("%Y-%m-%d %H:%M:%S")
    eight_days_ago = (now - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role,created_at) VALUES(?,?,?,'driver',?)",
            ("new-today", "today@example.test", "not-rendered", today),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role,created_at) VALUES(?,?,?,'driver',?)",
            ("new-this-week", "week@example.test", "not-rendered", six_days_ago),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role,created_at) VALUES(?,?,?,'driver',?)",
            ("old-user", "old@example.test", "not-rendered", eight_days_ago),
        )
    response = admin.get("/admin/users")
    assert response.status_code == 200
    assert b"Total registered users</span><strong>5" in response.data
    assert b"New registrations today</span><strong>1" in response.data
    assert b"New registrations in the last 7 days</span><strong>2" in response.data


def test_search_matches_username_or_email_and_escapes_html(user_management):
    _app, admin, _driver = user_management
    username_match = admin.get("/admin/users?q=regular-driver")
    assert b"regular@example.test" in username_match.data
    assert b"users-admin@example.test" not in username_match.data
    email_match = admin.get("/admin/users?q=users-admin%40example.test")
    assert b"users-admin@example.test" in email_match.data
    assert b"regular@example.test" not in email_match.data
    xss = admin.get("/admin/users?q=%3Cscript%3E")
    assert b"<script>" not in xss.data


def test_pagination_and_page_size(user_management):
    app, admin, _driver = user_management
    with app.app_context():
        db = get_db()
        password_hash = generate_password_hash("pagination-test-password")
        db.executemany(
            "INSERT INTO users(username,email,password_hash,role) VALUES(?,?,?,'driver')",
            [
                (
                    f"page-user-{index:02}",
                    f"page-user-{index:02}@example.test",
                    password_hash,
                )
                for index in range(21)
            ],
        )
    first = admin.get("/admin/users?per_page=10")
    second = admin.get("/admin/users?per_page=10&page=2")
    twenty = admin.get("/admin/users?per_page=20")
    assert first.status_code == second.status_code == twenty.status_code == 200
    assert b"Page 1 of 3" in first.data
    assert b"page-user-20@example.test" in first.data
    assert b"page-user-10@example.test" not in first.data
    assert b"page-user-10@example.test" in second.data
    assert b"page-user-00@example.test" not in second.data
    assert b"Page 1 of 2" in twenty.data
    assert b"page-user-01@example.test" in twenty.data


def test_empty_search_results_and_invalid_pages_are_safe(user_management):
    app, admin, _driver = user_management
    empty = admin.get("/admin/users?q=no-such-user")
    assert empty.status_code == 200
    assert b"No users match your search." in empty.data
    assert b"0 matching users" in empty.data
    for query in ("page=not-a-number", "page=-2", "page=99999", "per_page=999"):
        response = admin.get(f"/admin/users?{query}")
        assert response.status_code == 200
        assert b"users-admin@example.test" in response.data


def _user_id(app, username):
    with app.app_context():
        return (
            get_db()
            .execute("SELECT id FROM users WHERE username=?", (username,))
            .fetchone()["id"]
        )


def _assert_active(app, user_id, expected):
    with app.app_context():
        assert (
            get_db()
            .execute("SELECT is_active FROM users WHERE id=?", (user_id,))
            .fetchone()["is_active"]
            == expected
        )


def test_admin_can_deactivate_reactivate_and_block_existing_sessions(user_management):
    app, admin, driver = user_management
    user_id = _user_id(app, "regular-driver")

    response = admin.post(
        f"/admin/users/{user_id}/deactivate",
        data={"csrf_token": _csrf(admin, "/admin/users")},
    )
    assert response.status_code == 302
    _assert_active(app, user_id, 0)
    assert driver.get("/vehicles").status_code == 302
    response = driver.post(
        "/login",
        data={
            "csrf_token": _csrf(driver, "/login"),
            "username": "regular-driver",
            "password": "test-user-password",
        },
        follow_redirects=True,
    )
    assert b"Invalid username or password." in response.data

    response = admin.post(
        f"/admin/users/{user_id}/activate",
        data={"csrf_token": _csrf(admin, "/admin/users")},
    )
    assert response.status_code == 302
    _assert_active(app, user_id, 1)
    assert (
        driver.post(
            "/login",
            data={
                "csrf_token": _csrf(driver, "/login"),
                "username": "regular-driver",
                "password": "test-user-password",
            },
        ).status_code
        == 302
    )


def test_admin_cannot_deactivate_or_delete_own_account(user_management):
    app, admin, _driver = user_management
    admin_id = _user_id(app, "users-admin")
    for action in ("deactivate", "delete"):
        response = admin.post(
            f"/admin/users/{admin_id}/{action}",
            data={"csrf_token": _csrf(admin, "/admin/users")},
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert b"You cannot" in response.data
    _assert_active(app, admin_id, 1)
    with app.app_context():
        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM users WHERE id=?", (admin_id,))
            .fetchone()[0]
            == 1
        )


def test_mutation_routes_require_admin_and_csrf_and_are_post_only(user_management):
    app, admin, driver = user_management
    target_id = _user_id(app, "regular-driver")
    action_paths = [
        f"/admin/users/{target_id}/activate",
        f"/admin/users/{target_id}/deactivate",
        f"/admin/users/{target_id}/delete",
    ]
    assert driver.get(action_paths[-1]).status_code == 403
    anonymous = app.test_client()
    assert "/login" in anonymous.get(action_paths[-1]).headers["Location"]

    for path in action_paths:
        if path.endswith("/delete"):
            assert admin.get(path).status_code == 200
        else:
            assert admin.get(path).status_code == 405
        assert (
            driver.post(
                path, data={"csrf_token": _csrf(driver, "/admin/users")}
            ).status_code
            == 403
        )
        anonymous = app.test_client()
        token = _csrf(anonymous, "/login")
        assert anonymous.post(path, data={"csrf_token": token}).status_code == 302
        assert admin.post(path, data={}).status_code == 400

    _assert_active(app, target_id, 1)
    with app.app_context():
        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM users WHERE id=?", (target_id,))
            .fetchone()[0]
            == 1
        )


def test_delete_confirmation_is_read_only_and_invalid_ids_are_rejected(
    user_management,
):
    app, admin, _driver = user_management
    target_id = _user_id(app, "regular-driver")
    confirmation_url = f"/admin/users/{target_id}/delete"
    response = admin.get(confirmation_url)
    assert response.status_code == 200
    assert b"Confirm permanent deletion" in response.data
    assert b"regular-driver" in response.data
    with app.app_context():
        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM users WHERE id=?", (target_id,))
            .fetchone()[0]
            == 1
        )
    assert admin.get("/admin/users/999999/delete").status_code == 404
    assert (
        admin.post(
            "/admin/users/999999/deactivate",
            data={"csrf_token": _csrf(admin, "/admin/users")},
        ).status_code
        == 404
    )


def test_delete_cascades_only_private_data_and_preserves_shared_and_other_data(
    user_management,
):
    app, admin, _driver = user_management
    target_id = _user_id(app, "regular-driver")
    other_id = _user_id(app, "users-admin")
    with app.app_context():
        db = get_db()
        station_id = db.execute(
            "INSERT INTO map_stations(source_id,name,latitude,longitude,data_sources) "
            "VALUES('delete-test:1','Shared station',17.4,78.4,'test')"
        ).lastrowid
        db.execute(
            "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) "
            "VALUES(?,'Target EV',60,50,80,100,'CCS')",
            (target_id,),
        )
        db.execute(
            "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) "
            "VALUES(?,'Admin EV',60,50,80,100,'CCS')",
            (other_id,),
        )
        db.executemany(
            "INSERT INTO station_favorites(user_id,station_id) VALUES(?,?)",
            [(target_id, station_id), (other_id, station_id)],
        )
        db.executemany(
            "INSERT INTO trip_plans(user_id,origin,destination,plan_json) VALUES(?,?,?, '{}')",
            [(target_id, "A", "B"), (other_id, "C", "D")],
        )
        db.execute(
            "INSERT INTO station_reports(station_id,reporter_id,reviewed_by,report_json,note,status) "
            "VALUES(?,?,?,'{}','review record','approved')",
            (station_id, target_id, other_id),
        )

    confirmation_url = f"/admin/users/{target_id}/delete"
    response = admin.post(
        confirmation_url,
        data={"csrf_token": _csrf(admin, confirmation_url)},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"User account and private data deleted." in response.data
    with app.app_context():
        db = get_db()
        assert (
            db.execute("SELECT 1 FROM users WHERE id=?", (target_id,)).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT 1 FROM vehicles WHERE owner_id=?", (target_id,)
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT 1 FROM station_favorites WHERE user_id=?", (target_id,)
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT 1 FROM trip_plans WHERE user_id=?", (target_id,)
            ).fetchone()
            is None
        )
        assert (
            db.execute("SELECT 1 FROM users WHERE id=?", (other_id,)).fetchone()
            is not None
        )
        assert (
            db.execute(
                "SELECT 1 FROM vehicles WHERE owner_id=? AND model='Admin EV'",
                (other_id,),
            ).fetchone()
            is not None
        )
        assert (
            db.execute(
                "SELECT 1 FROM station_favorites WHERE user_id=? AND station_id=?",
                (other_id, station_id),
            ).fetchone()
            is not None
        )
        assert (
            db.execute(
                "SELECT 1 FROM trip_plans WHERE user_id=? AND origin='C'", (other_id,)
            ).fetchone()
            is not None
        )
        assert (
            db.execute(
                "SELECT 1 FROM map_stations WHERE id=?", (station_id,)
            ).fetchone()
            is not None
        )
        report = db.execute(
            "SELECT reporter_id,reviewed_by FROM station_reports WHERE station_id=?",
            (station_id,),
        ).fetchone()
        assert report["reporter_id"] is None
        assert report["reviewed_by"] == other_id
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_booking_history_prevents_permanent_deletion(user_management):
    app, admin, _driver = user_management
    target_id = _user_id(app, "regular-driver")
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO road_nodes(id,x,y) VALUES(1,0,0)")
        db.execute(
            "INSERT INTO stations(id,name,location,node_id,x,y,power_kw,price_kwh,connectors) "
            "VALUES(1,'Booking station','Town',1,0,0,50,10,'CCS')"
        )
        db.execute(
            "INSERT INTO charging_ports(id,station_id,port_number,power_kw,connector) "
            "VALUES(1,1,1,50,'CCS')"
        )
        vehicle_id = db.execute(
            "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) "
            "VALUES(?,'Booked EV',60,50,80,100,'CCS')",
            (target_id,),
        ).lastrowid
        db.execute(
            "INSERT INTO bookings(user_id,vehicle_id,station_id,port_id,start_utc,end_utc,energy_kwh,cost) "
            "VALUES(?,?,1,1,'2030-01-01T10:00:00Z','2030-01-01T11:00:00Z',10,100)",
            (target_id, vehicle_id),
        )

    page = admin.get("/admin/users")
    assert b"Booking history retained" in page.data
    response = admin.get(f"/admin/users/{target_id}/delete", follow_redirects=True)
    assert b"booking history that must be retained" in response.data
    response = admin.post(
        f"/admin/users/{target_id}/delete",
        data={"csrf_token": _csrf(admin, "/admin/users")},
        follow_redirects=True,
    )
    assert b"booking history that must be retained" in response.data
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT 1 FROM users WHERE id=?", (target_id,)).fetchone()
        assert db.execute(
            "SELECT 1 FROM bookings WHERE user_id=?", (target_id,)
        ).fetchone()
        assert db.execute("SELECT 1 FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()


def test_unexpected_foreign_key_failure_rolls_back_cascades(user_management):
    app, admin, _driver = user_management
    target_id = _user_id(app, "regular-driver")
    with app.app_context():
        db = get_db()
        vehicle_id = db.execute(
            "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) "
            "VALUES(?,'Rollback EV',60,50,80,100,'CCS')",
            (target_id,),
        ).lastrowid
        trip_id = db.execute(
            "INSERT INTO trip_plans(user_id,origin,destination,plan_json) VALUES(?,'A','B','{}')",
            (target_id,),
        ).lastrowid
        db.execute("CREATE TABLE delete_guard(user_id INTEGER REFERENCES users(id))")
        db.execute("INSERT INTO delete_guard(user_id) VALUES(?)", (target_id,))

    response = admin.post(
        f"/admin/users/{target_id}/delete",
        data={"csrf_token": _csrf(admin, "/admin/users")},
        follow_redirects=True,
    )
    assert b"related historical records must be retained" in response.data
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT 1 FROM users WHERE id=?", (target_id,)).fetchone()
        assert db.execute("SELECT 1 FROM vehicles WHERE id=?", (vehicle_id,)).fetchone()
        assert db.execute("SELECT 1 FROM trip_plans WHERE id=?", (trip_id,)).fetchone()
        assert db.execute(
            "SELECT 1 FROM delete_guard WHERE user_id=?", (target_id,)
        ).fetchone()
