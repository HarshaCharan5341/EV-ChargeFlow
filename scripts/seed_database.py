"""Reproducible synthetic network and demonstration fleet generator."""

import math
import random
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from database import get_db, transaction


def seed(reset=False, database=None):
    app = create_app({"DATABASE": database} if database else None)
    with app.app_context():
        db = get_db()
        with transaction(db):
            if reset:
                db.execute("DELETE FROM optimization_runs")
                db.execute("DELETE FROM charging_sessions")
                db.execute("DELETE FROM bookings")
                db.execute("DELETE FROM electricity_prices")
                db.execute("DELETE FROM charging_ports")
                db.execute("DELETE FROM stations")
                db.execute("DELETE FROM road_edges")
                db.execute("DELETE FROM road_nodes")
                db.execute("DELETE FROM vehicles")
                db.execute("DELETE FROM users WHERE username='network-simulation'")
            rng = random.Random(20261213)
            if db.execute("SELECT count(*) FROM road_nodes").fetchone()[0] == 0:
                for i in range(100):
                    db.execute(
                        "INSERT INTO road_nodes(id,x,y) VALUES(?,?,?)",
                        (
                            i,
                            (i % 10) * 8 + rng.random() * 1.5,
                            (i // 10) * 8 + rng.random() * 1.5,
                        ),
                    )
                pairs = set()
                for i in range(100):
                    if i % 10 < 9:
                        pairs.add((i, i + 1))
                    if i < 90:
                        pairs.add((i, i + 10))
                while len(pairs) < 260:
                    a, b = rng.sample(range(100), 2)
                    pairs.add(tuple(sorted((a, b))))
                for a, b in sorted(pairs):
                    na = db.execute(
                        "SELECT x,y FROM road_nodes WHERE id=?", (a,)
                    ).fetchone()
                    nb = db.execute(
                        "SELECT x,y FROM road_nodes WHERE id=?", (b,)
                    ).fetchone()
                    dist = math.hypot(na[0] - nb[0], na[1] - nb[1]) * 1.18
                    db.execute(
                        "INSERT INTO road_edges(from_node,to_node,distance,speed_kmh) VALUES(?,?,?,?)",
                        (a, b, round(dist, 3), rng.choice([30, 35, 40, 45, 50])),
                    )
            if db.execute("SELECT count(*) FROM stations").fetchone()[0] == 0:
                connectors = ["CCS", "Type 2", "CHAdeMO"]
                for i in range(50):
                    node = (i * 2) % 100
                    n = db.execute(
                        "SELECT x,y FROM road_nodes WHERE id=?", (node,)
                    ).fetchone()
                    con = connectors[i % 3]
                    power = [22, 50, 120, 150][i % 4]
                    db.execute(
                        "INSERT INTO stations(name,location,node_id,x,y,power_kw,price_kwh,status,connectors) VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            f"ChargePoint {i + 1:02d}",
                            [
                                "Central",
                                "North Loop",
                                "Riverfront",
                                "West Gate",
                                "South Market",
                            ][i % 5]
                            + f" Sector {(i // 5) + 1}",
                            node,
                            n[0],
                            n[1],
                            power,
                            round(14 + rng.random() * 10, 2),
                            "active",
                            con,
                        ),
                    )
                    sid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                    for p in range(1, 4):
                        db.execute(
                            "INSERT INTO charging_ports(station_id,port_number,power_kw,connector) VALUES(?,?,?,?)",
                            (sid, p, power, con),
                        )
                    for h in range(24):
                        db.execute(
                            "INSERT INTO electricity_prices(station_id,starts_utc,ends_utc,price_kwh) VALUES(?,?,?,?)",
                            (
                                sid,
                                f"2026-01-01T{h:02d}:00:00+00:00",
                                f"2026-01-01T{h:02d}:59:59+00:00",
                                round(12 + rng.random() * 12, 2),
                            ),
                        )
            if not db.execute(
                "SELECT 1 FROM users WHERE username='network-simulation'"
            ).fetchone():
                db.execute(
                    "INSERT INTO users(username,email,password_hash,role) VALUES(?,?,?,'driver')",
                    (
                        "network-simulation",
                        "simulation@chargeflow.invalid",
                        generate_password_hash(secrets.token_urlsafe(32)),
                    ),
                )
            owner = db.execute(
                "SELECT id FROM users WHERE username='network-simulation'"
            ).fetchone()[0]
            if (
                db.execute(
                    "SELECT count(*) FROM vehicles WHERE owner_id=?", (owner,)
                ).fetchone()[0]
                == 0
            ):
                for i in range(20):
                    db.execute(
                        "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(?,?,?,?,?,?,?)",
                        (
                            owner,
                            ["Metro EV", "Volt Sedan", "Urban Crossover", "Touring EV"][
                                i % 4
                            ],
                            45 + i * 2,
                            20 + (i * 7) % 45,
                            80,
                            50 + (i % 3) * 25,
                            ["CCS", "Type 2", "CHAdeMO"][i % 3],
                        ),
                    )
        print(
            f"Seed complete: {db.execute('SELECT count(*) FROM road_nodes').fetchone()[0]} nodes, {db.execute('SELECT count(*) FROM road_edges').fetchone()[0]} edges, {db.execute('SELECT count(*) FROM stations').fetchone()[0]} stations, {db.execute('SELECT count(*) FROM charging_ports').fetchone()[0]} ports."
        )


if __name__ == "__main__":
    seed("--reset" in sys.argv)
