import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class Config:
    SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
    DATABASE = os.environ.get(
        "CHARGEFLOW_DATABASE", str(ROOT / "database" / "chargeflow.sqlite3")
    )
    ENGINE = os.environ.get("CHARGEFLOW_ENGINE")
    ROUTE_ENGINE_URL = os.environ.get(
        "ROUTE_ENGINE_URL", "https://router.project-osrm.org"
    )
    GEOCODER_URL = os.environ.get("GEOCODER_URL", "https://photon.komoot.io")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get(
        "CHARGEFLOW_COOKIE_SECURE", "0"
    ).strip().lower() in ("1", "true", "yes")
    MAX_CONTENT_LENGTH = 1_000_000
