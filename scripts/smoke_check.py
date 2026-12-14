"""Quick local Flask route check, using a disposable SQLite file."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chargeflow import create_app

path = Path(".smoke.sqlite3")
app = create_app(
    {"TESTING": True, "SECRET_KEY": "smoke-test-key", "DATABASE": str(path)}
)
client = app.test_client()
page = client.get("/register")
token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
response = client.post(
    "/register",
    data={
        "csrf_token": token,
        "username": "smoke-user",
        "email": "smoke@example.test",
        "password": "test-password-long",
    },
    follow_redirects=True,
)
dashboard_rendered = b"Your charging overview" in response.data
print("registration", response.status_code, "dashboard rendered", dashboard_rendered)
if response.status_code != 200 or not dashboard_rendered:
    raise SystemExit("registration did not reach the driver dashboard")
print(
    "station listing",
    client.get("/stations").status_code,
    "vehicle page",
    client.get("/vehicles").status_code,
)
path.unlink(missing_ok=True)
for suffix in ("-wal", "-shm"):
    Path(str(path) + suffix).unlink(missing_ok=True)
