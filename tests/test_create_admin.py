import os
import secrets
import subprocess
import sys

import pytest

from chargeflow import create_app
from database import get_db
from scripts.create_admin import create_administrator


def test_admin_creation_is_idempotent_and_does_not_change_password(tmp_path):
    database = str(tmp_path / "admin.sqlite3")
    username = f"admin-{secrets.token_hex(4)}"
    email = f"{username}@example.test"
    password = secrets.token_urlsafe(18)

    assert create_administrator(username, email, password, database) is True
    app = create_app({"DATABASE": database})
    with app.app_context():
        original_hash = (
            get_db()
            .execute("SELECT password_hash FROM users WHERE username = ?", (username,))
            .fetchone()["password_hash"]
        )

    assert (
        create_administrator(
            username.upper(), email.upper(), secrets.token_urlsafe(18), database
        )
        is False
    )

    with app.app_context():
        db = get_db()
        rows = db.execute(
            "SELECT username, email, password_hash, role FROM users"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["username"] == username
    assert rows[0]["email"] == email
    assert rows[0]["role"] == "admin"
    assert rows[0]["password_hash"] == original_hash


def test_environment_bootstrap_is_idempotent(tmp_path):
    database = str(tmp_path / "admin.sqlite3")
    username = f"admin-{secrets.token_hex(4)}"
    email = f"{username}@example.test"
    env = os.environ.copy()
    env.update(
        {
            "CHARGEFLOW_DATABASE": database,
            "CHARGEFLOW_ADMIN_USERNAME": username,
            "CHARGEFLOW_ADMIN_EMAIL": email,
            "CHARGEFLOW_ADMIN_PASSWORD": secrets.token_urlsafe(18),
        }
    )

    first = subprocess.run(
        [sys.executable, "scripts/create_admin.py", "--from-env"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    second = subprocess.run(
        [sys.executable, "scripts/create_admin.py", "--from-env"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert first.stdout.strip() == "Administrator created."
    assert second.stdout.strip() == "Administrator already exists; no changes made."

    app = create_app({"DATABASE": database})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_admin_creation_rejects_username_or_email_conflicts(tmp_path):
    database = str(tmp_path / "admin.sqlite3")
    username = f"admin-{secrets.token_hex(4)}"
    email = f"{username}@example.test"
    create_administrator(username, email, secrets.token_urlsafe(18), database)

    with pytest.raises(ValueError, match="already uses"):
        create_administrator(
            username, f"other-{email}", secrets.token_urlsafe(18), database
        )

    app = create_app({"DATABASE": database})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_admin_creation_validates_credentials_before_writing(tmp_path):
    with pytest.raises(ValueError, match="Invalid username"):
        create_administrator(
            "ab", "not-an-email", "short", str(tmp_path / "admin.sqlite3")
        )
