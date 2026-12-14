import math

MAX_INDIVIDUAL_STATIONS = 2000
CLUSTER_GRID_SIZE = 40
MAX_MAP_ZOOM = 19
MAX_LATITUDE = 85.05112878

STATION_FIELDS = (
    "id",
    "name",
    "operator",
    "network",
    "address",
    "city",
    "district",
    "state",
    "latitude",
    "longitude",
    "connectors_text",
    "max_power_kw",
    "pricing",
)


def parse_map_viewport(args):
    try:
        west, south, east, north = (
            float(args[key]) for key in ("west", "south", "east", "north")
        )
        zoom = float(args["zoom"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Map bounds and zoom are required numeric values.") from exc

    if not all(math.isfinite(value) for value in (west, south, east, north, zoom)):
        raise ValueError("Map bounds and zoom must be finite numbers.")
    if not (
        -180 <= west < east <= 180
        and -MAX_LATITUDE <= south < north <= MAX_LATITUDE
    ):
        raise ValueError("Map bounds are outside the supported coordinate range.")
    if not 0 <= zoom <= MAX_MAP_ZOOM:
        raise ValueError(f"Map zoom must be between 0 and {MAX_MAP_ZOOM}.")

    q = args.get("q", "").strip()
    state = args.get("state", "").strip()
    connector = args.get("connector", "").strip()
    if len(q) > 80 or len(state) > 80 or len(connector) > 30:
        raise ValueError("A map filter exceeds its maximum length.")

    try:
        min_power = float(args.get("min_power") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Minimum charging power must be a number.") from exc
    if not math.isfinite(min_power) or not 0 <= min_power <= 500:
        raise ValueError("Minimum charging power must be between 0 and 500 kW.")

    return {
        "west": west,
        "south": south,
        "east": east,
        "north": north,
        "zoom": zoom,
        "q": q,
        "state": state,
        "connector": connector,
        "min_power": min_power,
        "favorite": args.get("favorite") == "1",
    }


def stations_in_viewport(db, viewport, user_id):
    where = [
        "latitude BETWEEN ? AND ?",
        "longitude BETWEEN ? AND ?",
    ]
    params = [
        viewport["south"],
        viewport["north"],
        viewport["west"],
        viewport["east"],
    ]
    if viewport["q"]:
        where.append(
            "(name LIKE ? OR operator LIKE ? OR city LIKE ? OR district LIKE ? OR state LIKE ?)"
        )
        pattern = f"%{viewport['q']}%"
        params.extend([pattern] * 5)
    if viewport["state"]:
        where.append("state=?")
        params.append(viewport["state"])
    if viewport["connector"]:
        where.append("COALESCE(connectors_text,'') LIKE ?")
        params.append(f"%{viewport['connector']}%")
    if viewport["min_power"]:
        where.append("COALESCE(max_power_kw,0)>=?")
        params.append(viewport["min_power"])
    if viewport["favorite"]:
        where.append(
            "id IN (SELECT station_id FROM station_favorites WHERE user_id=?)"
        )
        params.append(user_id)

    predicate = " AND ".join(where)
    total = db.execute(
        f"SELECT COUNT(*) AS n FROM map_stations WHERE {predicate}", params
    ).fetchone()["n"]

    if total > MAX_INDIVIDUAL_STATIONS:
        cell_lat = max(
            (viewport["north"] - viewport["south"]) / CLUSTER_GRID_SIZE, 0.00001
        )
        cell_lon = max(
            (viewport["east"] - viewport["west"]) / CLUSTER_GRID_SIZE, 0.00001
        )
        rows = db.execute(
            f"""
            SELECT AVG(latitude) AS latitude, AVG(longitude) AS longitude,
                   COUNT(*) AS count
            FROM map_stations
            WHERE {predicate}
            GROUP BY CAST((latitude-?)/? AS INTEGER),
                     CAST((longitude-?)/? AS INTEGER)
            """,
            (*params, viewport["south"], cell_lat, viewport["west"], cell_lon),
        ).fetchall()
        return {
            "total": total,
            "clustered": True,
            "stations": [
                {
                    "latitude": row["latitude"],
                    "longitude": row["longitude"],
                    "cluster_count": row["count"],
                }
                for row in rows
            ],
        }

    columns = ",".join(STATION_FIELDS)
    rows = db.execute(
        f"SELECT {columns} FROM map_stations WHERE {predicate} ORDER BY id LIMIT ?",
        (*params, MAX_INDIVIDUAL_STATIONS),
    ).fetchall()
    return {
        "total": total,
        "clustered": False,
        "stations": [dict(row) for row in rows],
    }
