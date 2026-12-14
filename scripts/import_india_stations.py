"""Fetch and import the ODbL India EV station snapshot into map_stations."""

import csv
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data" / "india_charging_stations.csv"
SOURCE_URL = "https://raw.githubusercontent.com/reclaimchennai/india-ev-charging-dataset/main/data/charging_stations.csv"


def download():
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        SOURCE_URL, headers={"User-Agent": "EV-ChargeFlow/1.0 (open data importer)"}
    )
    temp = CSV_PATH.with_suffix(".csv.part")
    with (
        urllib.request.urlopen(request, timeout=60) as response,
        temp.open("wb") as output,
    ):
        if response.status != 200:
            raise RuntimeError(f"Dataset download returned HTTP {response.status}")
        total = 0
        while chunk := response.read(128 * 1024):
            total += len(chunk)
            if total > 50_000_000:
                raise ValueError("Dataset exceeds 50 MB safety limit")
            output.write(chunk)
    temp.replace(CSV_PATH)
    return total


def number(row, key, integer=False):
    value = (row.get(key) or "").strip()
    if not value:
        return None
    try:
        return int(float(value)) if integer else float(value)
    except ValueError:
        return None


def import_data(reset=False):
    if not CSV_PATH.is_file():
        download()
    sys.path.insert(0, str(ROOT))
    from chargeflow import create_app
    from database import get_db, transaction

    app = create_app()
    with app.app_context():
        db = get_db()
        inserted = 0
        skipped = 0
        duplicate_keys = {}
        previous_count = db.execute("SELECT COUNT(*) n FROM map_stations").fetchone()[
            "n"
        ]
        with (
            CSV_PATH.open("r", encoding="utf-8-sig", newline="") as source,
            transaction(db),
        ):
            if reset:
                db.execute("DELETE FROM map_stations")
            reader = csv.DictReader(source)
            required = {
                "name",
                "lat",
                "lng",
                "state",
                "connectors",
                "max_power_kw",
                "sources",
            }
            if not required.issubset(reader.fieldnames or []):
                raise ValueError("Station CSV has an unsupported schema")
            for row in reader:
                lat, lon = number(row, "lat"), number(row, "lng")
                if (
                    lat is None
                    or lon is None
                    or not 6 <= lat <= 38.5
                    or not 68 <= lon <= 98.5
                ):
                    skipped += 1
                    continue
                key = json.dumps(
                    row, sort_keys=True, ensure_ascii=False, separators=(",", ":")
                )
                digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
                duplicate_number = duplicate_keys.get(digest, 0)
                duplicate_keys[digest] = duplicate_number + 1
                source_id = f"{digest}-{duplicate_number}"
                vals = (
                    source_id,
                    (row.get("name") or "Unnamed charging location").strip(),
                    row.get("operator") or None,
                    row.get("network") or None,
                    row.get("state") or None,
                    row.get("district") or None,
                    row.get("city") or None,
                    row.get("address") or None,
                    row.get("postcode") or None,
                    lat,
                    lon,
                    row.get("connectors") or None,
                    number(row, "max_power_kw"),
                    number(row, "ac_points", True),
                    number(row, "dc_points", True),
                    number(row, "n_points", True),
                    row.get("access") or None,
                    row.get("pricing") or None,
                    row.get("phone") or None,
                    row.get("url") or None,
                    row.get("sources") or "EV Charge India",
                    number(row, "n_sources", True) or 1,
                    row.get("last_updated") or None,
                )
                db.execute(
                    """INSERT INTO map_stations(source_id,name,operator,network,state,district,city,address,postcode,latitude,longitude,connectors_text,max_power_kw,ac_points,dc_points,total_points,access,pricing,phone,source_url,data_sources,source_count,source_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET name=excluded.name,operator=excluded.operator,network=excluded.network,state=excluded.state,district=excluded.district,city=excluded.city,address=excluded.address,postcode=excluded.postcode,latitude=excluded.latitude,longitude=excluded.longitude,connectors_text=excluded.connectors_text,max_power_kw=excluded.max_power_kw,ac_points=excluded.ac_points,dc_points=excluded.dc_points,total_points=excluded.total_points,access=excluded.access,pricing=excluded.pricing,phone=excluded.phone,source_url=excluded.source_url,data_sources=excluded.data_sources,source_count=excluded.source_count,source_updated_at=excluded.source_updated_at""",
                    vals,
                )
                inserted += 1
        digest = hashlib.sha256(CSV_PATH.read_bytes()).hexdigest()
        current_count = db.execute("SELECT COUNT(*) n FROM map_stations").fetchone()[
            "n"
        ]
        db.execute(
            "INSERT INTO station_import_runs(rows_seen,rows_skipped,source_sha256) VALUES(?,?,?)",
            (inserted, skipped, digest),
        )
        print(
            f"Imported {inserted:,} India station rows; skipped {skipped:,}; snapshot count {previous_count:,} -> {current_count:,}."
        )
        return inserted, skipped


if __name__ == "__main__":
    try:
        if "--refresh" in sys.argv:
            download()
        import_data("--reset" in sys.argv)
    except Exception as exc:
        raise SystemExit(f"Import failed: {exc}")
