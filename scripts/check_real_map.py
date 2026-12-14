"""Render the complete imported India map once through Flask's real template."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chargeflow import create_app
from database import get_db

app = create_app()
client = app.test_client()
with app.app_context():
    user = (
        get_db()
        .execute(
            "SELECT id,username,role FROM users WHERE role='driver' ORDER BY id LIMIT 1"
        )
        .fetchone()
    )
    count = get_db().execute("SELECT COUNT(*) n FROM map_stations").fetchone()["n"]
if not user:
    raise SystemExit("Create/seed a driver user first.")
with client.session_transaction() as state:
    state.update(user_id=user["id"], username=user["username"], role=user["role"])
response = client.get("/india-map")
print(
    f"HTTP {response.status_code}; imported stations {count:,}; rendered HTML {len(response.data):,} bytes; marker elements {response.data.count(b'real-station-dot'):,}."
)
if response.status_code != 200 or response.data.count(b"real-station-dot") != count:
    raise SystemExit("Map render did not include every imported point.")
