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
        assert "status" not in columns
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
    assert b"Account status" not in response.data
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
