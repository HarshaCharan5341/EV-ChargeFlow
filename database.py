import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g


def get_db():
    if "db" not in g:
        path = Path(current_app.config["DATABASE"])
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        g.db = conn
    return g.db


def close_db(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    schema = Path(__file__).parent / "database" / "schema.sql"
    db = get_db()
    db.executescript(schema.read_text(encoding="utf-8"))
    user_columns = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
    if "is_active" not in user_columns:
        db.execute(
            "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1))"
        )
    columns = {row["name"] for row in db.execute("PRAGMA table_info(vehicles)")}
    additions = {
        "real_world_wh_per_km": "REAL NOT NULL DEFAULT 180 CHECK(real_world_wh_per_km BETWEEN 50 AND 1000)",
        "brand": "TEXT NOT NULL DEFAULT 'Other'",
        "battery_health_pct": "REAL NOT NULL DEFAULT 100 CHECK(battery_health_pct BETWEEN 50 AND 100)",
        "city_wh_per_km": "REAL",
        "highway_wh_per_km": "REAL",
    }
    for name, definition in additions.items():
        if name not in columns:
            db.execute(f"ALTER TABLE vehicles ADD COLUMN {name} {definition}")
    map_columns = {row["name"] for row in db.execute("PRAGMA table_info(map_stations)")}
    if "accessibility_notes" not in map_columns:
        db.execute("ALTER TABLE map_stations ADD COLUMN accessibility_notes TEXT")


@contextmanager
def transaction(conn=None):
    db = conn or get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    else:
        db.commit()
