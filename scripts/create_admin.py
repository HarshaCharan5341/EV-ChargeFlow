"""Create an administrator interactively or from explicitly configured environment values."""

import argparse
import getpass
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db, transaction


def validate_credentials(username, email, password):
    username = username.strip()
    email = email.strip().lower()
    if (
        len(username) < 3
        or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
        or len(password) < 12
    ):
        raise ValueError("Invalid username, email, or password length.")
    return username, email


def create_administrator(username, email, password, database=None):
    username, email = validate_credentials(username, email, password)
    app_config = {"DATABASE": database} if database else None
    app = create_app(app_config)
    with app.app_context():
        db = get_db()
        with transaction(db):
            existing = db.execute(
                """SELECT username, email, role FROM users
                   WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE""",
                (username, email),
            ).fetchall()
            if existing:
                if (
                    len(existing) == 1
                    and existing[0]["role"] == "admin"
                    and existing[0]["username"].casefold() == username.casefold()
                    and existing[0]["email"].casefold() == email.casefold()
                ):
                    return False
                raise ValueError(
                    "An account already uses this username or email; no administrator was created."
                )
            get_db().execute(
                "INSERT INTO users(username,email,password_hash,role) VALUES(?,?,?,'admin')",
                (username, email, generate_password_hash(password)),
            )
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--from-env",
        action="store_true",
        help="read CHARGEFLOW_ADMIN_USERNAME, CHARGEFLOW_ADMIN_EMAIL, and CHARGEFLOW_ADMIN_PASSWORD",
    )
    args = parser.parse_args(argv)
    if args.from_env:
        username = os.environ.get("CHARGEFLOW_ADMIN_USERNAME", "")
        email = os.environ.get("CHARGEFLOW_ADMIN_EMAIL", "")
        password = os.environ.get("CHARGEFLOW_ADMIN_PASSWORD", "")
        if not username or not email or not password:
            raise SystemExit(
                "--from-env requires CHARGEFLOW_ADMIN_USERNAME, "
                "CHARGEFLOW_ADMIN_EMAIL, and CHARGEFLOW_ADMIN_PASSWORD."
            )
    else:
        username = input("Administrator username: ").strip()
        email = input("Administrator email: ").strip().lower()
        password = getpass.getpass("Password (at least 12 characters): ")

    try:
        created = create_administrator(username, email, password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(
        "Administrator created."
        if created
        else "Administrator already exists; no changes made."
    )


if __name__ == "__main__":
    main()
