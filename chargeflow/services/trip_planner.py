"""Range-aware stop optimization over OSRM road routes and station data."""

import math
import re
from urllib.parse import quote, urlencode

from .routing import geocode_india, road_matrix, road_route


def _km(a, b):
    lat1, lon1 = math.radians(a[1]), math.radians(a[0])
    lat2, lon2 = math.radians(b[1]), math.radians(b[0])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return 6371 * 2 * math.atan2(math.sqrt(h), math.sqrt(max(0, 1 - h)))


def _path_samples(coordinates, total_route_km, corridor_km, spacing_km=2.0):
    segments, geometry_km = [], 0.0
    for a, b in zip(coordinates, coordinates[1:]):
        length = _km(a, b)
        if length > 0:
            segments.append((a, b, length, geometry_km))
            geometry_km += length
    if geometry_km <= 0:
        raise RuntimeError("Could not measure the road route geometry.")
    scale = total_route_km / geometry_km
    cell = max(0.08, corridor_km / 220)
    grid = {}
    for a, b, length, start in segments:
        count = max(1, math.ceil(length * scale / spacing_km))
        for i in range(count + 1):
            fraction = i / count
            lon = a[0] + (b[0] - a[0]) * fraction
            lat = a[1] + (b[1] - a[1]) * fraction
            along = (start + length * fraction) * scale
            grid.setdefault(
                (math.floor(lon / cell), math.floor(lat / cell)), []
            ).append((lon, lat, along))
    return grid, cell


def _station_position(station, grid, cell, corridor_km):
    lon, lat = float(station["longitude"]), float(station["latitude"])
    gx, gy = math.floor(lon / cell), math.floor(lat / cell)
    best = None
    for x in range(gx - 2, gx + 3):
        for y in range(gy - 2, gy + 3):
            for point in grid.get((x, y), ()):
                distance = _km((lon, lat), (point[0], point[1]))
                if best is None or distance < best[0]:
                    best = (distance, point[2])
    return best if best and best[0] <= corridor_km else None


def _compatible(connector, text):
    tags = (text or "").casefold().replace(" ", "")
    if connector == "CCS":
        return "ccs" in tags or "type2_combo" in tags or "combo-ccs" in tags
    if connector == "Type 2":
        return "type2" in tags or "type_2" in tags
    if connector == "CHAdeMO":
        return "chademo" in tags
    return False


def _power(station):
    if station.get("max_power_kw"):
        return float(station["max_power_kw"])
    values = [
        float(v)
        for v in re.findall(
            r"@\s*([0-9]+(?:\.[0-9]+)?)\s*kW",
            station.get("connectors_text") or "",
            re.I,
        )
    ]
    return max(values) if values else None


def _price(station):
    value = station.get("pricing") or ""
    match = re.search(
        r"(?:\u20b9|Rs\.?\s*)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:/|per\s*)\s*kWh", value, re.I
    )
    return float(match.group(1)) if match else None


_GOOGLE_MAPS_DIR_BASE = "https://www.google.com/maps/dir/"
_DESKTOP_MAX_WAYPOINTS = 9
_MOBILE_MAX_WAYPOINTS = 3
_MAX_MAPS_URL_LEN = 2048


def _valid_coord(lat, lon):
    try:
        lat_f, lon_f = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None
    return lat_f, lon_f


def _build_google_maps_url(origin_query, dest_query, waypoint_queries=()):
    params = [
        ("api", "1"),
        ("origin", origin_query),
        ("destination", dest_query),
    ]
    if waypoint_queries:
        params.append(("waypoints", "|".join(waypoint_queries)))
    params.append(("travelmode", "driving"))
    return f"{_GOOGLE_MAPS_DIR_BASE}?{urlencode(params, quote_via=quote)}"


def _endpoint_node(loc):
    if not isinstance(loc, dict):
        return None
    has_coords = "latitude" in loc or "longitude" in loc
    coords = _valid_coord(loc.get("latitude"), loc.get("longitude")) if has_coords else None
    if has_coords and coords is None:
        return None
    coord_query = f"{coords[0]},{coords[1]}" if coords else None
    raw_addr = (
        loc.get("input_address") or loc.get("label") or loc.get("address") or ""
    )
    clean_addr = " ".join(str(raw_addr).split())
    query = coord_query or clean_addr
    if not query:
        return None
    label = clean_addr or coord_query
    return {"query": query, "coord_query": coord_query or query, "label": label}


def _station_node(station):
    if not isinstance(station, dict):
        return None
    has_coords = "latitude" in station or "longitude" in station
    coords = (
        _valid_coord(station.get("latitude"), station.get("longitude"))
        if has_coords
        else None
    )
    if has_coords and coords is None:
        return None
    coord_query = f"{coords[0]},{coords[1]}" if coords else None
    address = " ".join(str(station.get("address") or "").split())
    name = " ".join(str(station.get("name") or "").split())
    city = " ".join(str(station.get("city") or station.get("state") or "").split())
    fallback_addr = address or ", ".join(p for p in (name, city) if p)
    query = coord_query or fallback_addr
    if not query:
        return None
    label = name or fallback_addr or coord_query
    return {"query": query, "coord_query": coord_query or query, "label": label}


def _split_google_maps_segments(nodes, max_waypoints, max_url_len=_MAX_MAPS_URL_LEN):
    segments = []
    start_idx = 0
    total_nodes = len(nodes)
    while start_idx < total_nodes - 1:
        max_end = min(total_nodes - 1, start_idx + max_waypoints + 1)
        chosen = None
        for end_idx in range(max_end, start_idx, -1):
            wp_queries = [nodes[k]["query"] for k in range(start_idx + 1, end_idx)]
            url = _build_google_maps_url(
                nodes[start_idx]["query"], nodes[end_idx]["query"], wp_queries
            )
            if len(url) <= max_url_len:
                chosen = (end_idx, url)
                break
            if end_idx == start_idx + 1:
                # Fallback to coordinate queries if raw address text exceeds 2048 chars.
                compact_url = _build_google_maps_url(
                    nodes[start_idx]["coord_query"],
                    nodes[end_idx]["coord_query"],
                    [],
                )
                chosen = (end_idx, compact_url if len(compact_url) <= len(url) else url)
                break
        end_idx, url = chosen
        segments.append(
            {
                "index": len(segments) + 1,
                "from_label": nodes[start_idx]["label"],
                "to_label": nodes[end_idx]["label"],
                "stops": [nodes[k]["label"] for k in range(start_idx + 1, end_idx)],
                "url": url,
            }
        )
        start_idx = end_idx
    total = len(segments)
    for seg in segments:
        seg["total"] = total
    return segments


def build_google_maps_directions(direction_nodes):
    """Build Google Maps Directions URLs for desktop and mobile with segment fallback."""
    if not direction_nodes or len(direction_nodes) < 2:
        return {
            "directions_url": None,
            "directions_segments": [],
            "mobile_directions_url": None,
            "mobile_directions_segments": [],
            "directions_error": "Valid starting location and destination are required to open Google Maps directions.",
        }
    if any(node is None for node in direction_nodes):
        return {
            "directions_url": None,
            "directions_segments": [],
            "mobile_directions_url": None,
            "mobile_directions_segments": [],
            "directions_error": "Route directions unavailable because one or more locations have missing or invalid coordinates.",
        }
    desktop_segments = _split_google_maps_segments(
        direction_nodes, _DESKTOP_MAX_WAYPOINTS
    )
    mobile_segments = _split_google_maps_segments(
        direction_nodes, _MOBILE_MAX_WAYPOINTS
    )
    return {
        "directions_url": desktop_segments[0]["url"],
        "directions_segments": desktop_segments,
        "mobile_directions_url": mobile_segments[0]["url"],
        "mobile_directions_segments": mobile_segments,
        "directions_error": None,
    }


def _directions_url(points):
    nodes = []
    for pt in points or ():
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            nodes.append(None)
            continue
        coords = _valid_coord(pt[1], pt[0])
        if coords is None:
            nodes.append(None)
        else:
            q = f"{coords[0]},{coords[1]}"
            nodes.append({"query": q, "coord_query": q, "label": q})
    return build_google_maps_directions(nodes)["directions_url"]


def ensure_google_maps_directions(trip):
    """Ensure saved or legacy trip dicts have Google Maps Directions URLs and segments."""
    if not isinstance(trip, dict):
        return trip
    existing_url = trip.get("directions_url") or ""
    if (
        isinstance(trip.get("directions_segments"), list)
        and existing_url.startswith(_GOOGLE_MAPS_DIR_BASE)
    ):
        return trip
    if trip.get("directions_error"):
        return trip
    nodes = trip.get("direction_nodes")
    if not nodes:
        origin_node = _endpoint_node(trip.get("origin"))
        dest_node = _endpoint_node(trip.get("destination"))
        if origin_node and dest_node:
            stop_nodes = [_station_node(s.get("station")) for s in (trip.get("stops") or ())]
            if trip.get("round_trip"):
                outbound_stops = [
                    _station_node(s.get("station"))
                    for s in (trip.get("stops") or ())
                    if s.get("direction") != "Return"
                ]
                return_stops = [
                    _station_node(s.get("station"))
                    for s in (trip.get("stops") or ())
                    if s.get("direction") == "Return"
                ]
                nodes = [origin_node, *outbound_stops, dest_node, *return_stops, origin_node]
            else:
                nodes = [origin_node, *stop_nodes, dest_node]
        else:
            nodes = None
    trip.update(build_google_maps_directions(nodes))
    return trip


def _plan_on_route(
    db,
    origin,
    destination,
    waypoints,
    route,
    vehicle,
    start_percent,
    reserve_percent,
    corridor_km,
    objective,
    avoid_tolls,
    wh_per_km,
    router_url,
    required_station_ids=None,
    avoided_station_ids=None,
):
    required_station_ids = set(required_station_ids or ())
    avoided_station_ids = set(avoided_station_ids or ())
    route_km = route["distance_m"] / 1000
    capacity = float(vehicle["battery_kwh"]) * (
        float(vehicle.get("battery_health_pct") or 100) / 100
    )
    reserve, soc = float(reserve_percent), float(start_percent)
    if not 50 <= wh_per_km <= 1000:
        raise ValueError(
            "Vehicle consumption must be between 50 and 1000 Wh/km. Check the saved vehicle profile."
        )
    if not 0 <= reserve < soc <= 100:
        raise ValueError(
            "Starting charge must be greater than the reserve percentage and both values must be between 0 and 100."
        )
    initial_range = max(0, soc - reserve) / 100 * capacity * 1000 / wh_per_km
    full_range = (100 - reserve) / 100 * capacity * 1000 / wh_per_km
    if route_km <= 0:
        raise RuntimeError(
            "Starting point and destination appear to be the same place."
        )
    grid, cell = _path_samples(route["coordinates"], route_km, corridor_km)
    margin = max(0.5, corridor_km / 100)
    lons = [p[0] for p in route["coordinates"]]
    lats = [p[1] for p in route["coordinates"]]
    rows = db.execute(
        "SELECT * FROM map_stations WHERE latitude BETWEEN ? AND ? AND longitude BETWEEN ? AND ?",
        (
            max(6, min(lats) - margin),
            min(38.5, max(lats) + margin),
            max(68, min(lons) - margin),
            min(98.5, max(lons) + margin),
        ),
    ).fetchall()
    candidates = []
    for row in rows:
        station = dict(row)
        if station["id"] in avoided_station_ids:
            continue
        if not _compatible(vehicle["connector"], station.get("connectors_text")):
            continue
        power = _power(station)
        if not power:
            continue
        position = _station_position(station, grid, cell, corridor_km)
        if position:
            station.update(
                route_position_km=position[1],
                route_offset_km=position[0],
                route_power_kw=min(float(vehicle["max_power_kw"]), power),
                reported_price_kwh=_price(station),
            )
            candidates.append(station)
    bins = {}
    for station in candidates:
        bins.setdefault(int(station["route_position_km"] // 25), []).append(station)
    selected = []
    for group in bins.values():
        group.sort(key=lambda s: s["route_offset_km"])
        selected.extend(s for s in group if s["id"] in required_station_ids)
        selected.extend(s for s in group[:2] if s["id"] not in required_station_ids)
    selected.sort(key=lambda s: s["route_position_km"])
    selected_ids = {s["id"] for s in selected}
    missing_required = required_station_ids - selected_ids
    if missing_required:
        raise RuntimeError(
            "A required station is not compatible with this vehicle or lies outside the selected route corridor."
        )
    if len(selected) > 40:
        required = [s for s in selected if s["id"] in required_station_ids]
        optional = [s for s in selected if s["id"] not in required_station_ids]
        slots = max(0, 40 - len(required))
        if len(optional) > slots:
            step = (len(optional) - 1) / max(1, slots - 1)
            optional = (
                [optional[round(i * step)] for i in range(slots)] if slots else []
            )
        selected = required + optional
        selected.sort(key=lambda s: s["route_position_km"])
    waypoint_events = []
    for waypoint in waypoints:
        projected = _station_position(
            {"longitude": waypoint["longitude"], "latitude": waypoint["latitude"]},
            grid,
            cell,
            1000,
        )
        if projected:
            waypoint_events.append((projected[1], waypoint))
    matrix_events = [(s["route_position_km"], "station", s) for s in selected] + [
        (pos, "waypoint", p) for pos, p in waypoint_events
    ]
    matrix_events.sort(key=lambda event: event[0])
    points = [(origin["longitude"], origin["latitude"])]
    station_matrix_indexes = {}
    waypoint_matrix_indexes = []
    for _, kind, event in matrix_events:
        if kind == "station":
            station_matrix_indexes[event["id"]] = len(points)
            points.append((event["longitude"], event["latitude"]))
        else:
            waypoint_matrix_indexes.append((_, len(points)))
            points.append((event["longitude"], event["latitude"]))
    destination_matrix_index = len(points)
    points.append((destination["longitude"], destination["latitude"]))
    distances, durations, toll_matrix_applied = road_matrix(
        points, router_url, avoid_tolls=avoid_tolls
    )
    nodes = [None] + selected + [None]
    positions = [0.0] + [s["route_position_km"] for s in selected] + [route_km]
    matrix_indexes = (
        [0]
        + [station_matrix_indexes[s["id"]] for s in selected]
        + [destination_matrix_index]
    )
    count = len(nodes)
    best = [None] * count
    previous = [None] * count
    edge_data = {}
    best[0] = (0.0,) if objective == "fastest" else (0.0, 0.0)
    full_usable = capacity * (100 - reserve) / 100
    initial_usable = capacity * (soc - reserve) / 100
    for i in range(count - 1):
        if best[i] is None:
            continue
        for j in range(i + 1, count):
            if positions[j] <= positions[i] + 0.5:
                continue
            if any(
                nodes[k] is not None and nodes[k]["id"] in required_station_ids
                for k in range(i + 1, j)
            ):
                continue
            mandatory = [
                k
                for pos, k in waypoint_matrix_indexes
                if positions[i] < pos < positions[j]
            ]
            sequence = [matrix_indexes[i]] + mandatory + [matrix_indexes[j]]
            pairs = [(a, b) for a, b in zip(sequence, sequence[1:])]
            if any(
                distances[a][b] is None or durations[a][b] is None for a, b in pairs
            ):
                continue
            metres = sum(distances[a][b] for a, b in pairs)
            seconds = sum(durations[a][b] for a, b in pairs)
            leg_km = float(metres) / 1000
            energy = leg_km * wh_per_km / 1000
            if energy > (initial_usable if i == 0 else full_usable):
                continue
            charge_energy = charge_min = charge_cost = 0.0
            if i > 0:
                surplus = 0.0
                if previous[i] == 0:
                    surplus = max(0.0, initial_usable - edge_data[(0, i)]["energy_kwh"])
                charge_energy = max(0.0, energy - surplus)
                if charge_energy <= 0.001:
                    continue
                charge_min = charge_energy / (nodes[i]["route_power_kw"] * 0.9) * 60
                rate = nodes[i]["reported_price_kwh"]
                if (
                    objective == "lowest_reported_cost"
                    and rate is None
                    and charge_energy > 0
                ):
                    continue
                if rate is not None:
                    charge_cost = charge_energy / 0.9 * rate
            drive_min = float(seconds) / 60
            leg_time = drive_min + charge_min
            if objective == "fastest":
                candidate_score = (best[i][0] + leg_time,)
            elif objective == "fewest_stops":
                candidate_score = (
                    best[i][0] + (1 if i > 0 else 0),
                    best[i][1] + leg_time,
                )
            else:
                candidate_score = (best[i][0] + charge_cost, best[i][1] + leg_time)
            if best[j] is None or candidate_score < best[j]:
                best[j] = candidate_score
                previous[j] = i
                edge_data[(i, j)] = {
                    "distance_km": leg_km,
                    "drive_min": drive_min,
                    "energy_kwh": energy,
                    "charge_energy_kwh": charge_energy,
                    "charge_min": charge_min,
                    "charge_cost": charge_cost,
                }
    destination_index = count - 1
    if previous[destination_index] is None:
        if objective == "lowest_reported_cost":
            raise RuntimeError(
                "No feasible plan using stations with reported tariffs was found. Choose fastest or fewest stops, or widen the station corridor."
            )
        raise RuntimeError(
            f"No feasible charging plan found. Estimated current range to reserve is {initial_range:.0f} km and full range to reserve is {full_range:.0f} km. Try a lower reserve, a higher starting charge, or a wider station corridor."
        )
    path, cursor = [], destination_index
    while cursor is not None:
        path.append(cursor)
        cursor = previous[cursor]
    path.reverse()
    stops = []
    driving = distance = charging = cost = 0.0
    current_soc = soc
    soc_profile = [{"distance_km": 0.0, "soc": soc, "kind": "start"}]
    for a, b in zip(path, path[1:]):
        edge = edge_data[(a, b)]
        driving += edge["drive_min"]
        distance += edge["distance_km"]
        current_soc -= edge["energy_kwh"] / capacity * 100
        if b > 0 and nodes[b] is not None:
            nodes[b]["arrival_percent"] = current_soc
            soc_profile.append(
                {"distance_km": distance, "soc": current_soc, "kind": "arrival"}
            )
        if a > 0:
            station = nodes[a]
            charging += edge["charge_min"]
            cost += edge["charge_cost"]
            gained = edge["charge_energy_kwh"]
            departure = min(100.0, current_soc + gained / capacity * 100)
            stops.append(
                {
                    "station": station,
                    "distance_from_previous_km": edge["distance_km"],
                    "drive_min": edge["drive_min"],
                    "charge_kwh": gained / 0.9,
                    "charge_min": edge["charge_min"],
                    "arrival_percent": station.get("arrival_percent", reserve),
                    "departure_percent": departure,
                    "reported_cost": edge["charge_cost"]
                    if station["reported_price_kwh"] is not None
                    else None,
                }
            )
            current_soc = departure
            soc_profile.append(
                {"distance_km": distance, "soc": current_soc, "kind": "departure"}
            )
    soc_profile.append(
        {"distance_km": distance, "soc": current_soc, "kind": "destination"}
    )
    ordered_points = [(origin["longitude"], origin["latitude"], 0.0)]
    ordered_nodes = [(0.0, _endpoint_node(origin))]
    for waypoint in waypoints:
        pos = _station_position(
            {"longitude": waypoint["longitude"], "latitude": waypoint["latitude"]},
            grid,
            cell,
            1000,
        )
        if pos:
            ordered_points.append((waypoint["longitude"], waypoint["latitude"], pos[1]))
            ordered_nodes.append((pos[1], _endpoint_node(waypoint)))
    for stop in stops:
        ordered_points.append(
            (
                stop["station"]["longitude"],
                stop["station"]["latitude"],
                stop["station"]["route_position_km"],
            )
        )
        ordered_nodes.append(
            (stop["station"]["route_position_km"], _station_node(stop["station"]))
        )
    ordered_points.sort(key=lambda p: p[2])
    ordered_nodes.sort(key=lambda item: item[0])
    direction_points = [(p[0], p[1]) for p in ordered_points] + [
        (destination["longitude"], destination["latitude"])
    ]
    direction_nodes = [item[1] for item in ordered_nodes] + [
        _endpoint_node(destination)
    ]
    directions = build_google_maps_directions(direction_nodes)
    return {
        "origin": origin,
        "destination": destination,
        "waypoints": waypoints,
        "route_km": distance,
        "route_drive_min": route["duration_s"] / 60,
        "estimated_drive_min": driving,
        "charge_min": charging,
        "total_min": driving + charging,
        "current_range_km": initial_range,
        "full_range_km": full_range,
        "reserve_percent": reserve,
        "start_percent": soc,
        "end_percent": current_soc,
        "consumption": wh_per_km,
        "stops": stops,
        **directions,
        "direction_points": direction_points,
        "direction_nodes": direction_nodes,
        "route_coordinates": route["coordinates"],
        "soc_profile": soc_profile,
        "reported_cost": cost
        if all(s["reported_cost"] is not None for s in stops)
        else None,
        "toll_avoidance_applied": route.get("toll_avoidance_applied", True)
        and toll_matrix_applied,
    }


def _svg_profile(trip):
    coords = trip["route_coordinates"]
    min_lon, max_lon = min(p[0] for p in coords), max(p[0] for p in coords)
    min_lat, max_lat = min(p[1] for p in coords), max(p[1] for p in coords)
    span_lon = max(max_lon - min_lon, 0.01)
    span_lat = max(max_lat - min_lat, 0.01)
    trip["route_svg"] = " ".join(
        f"{20 + (p[0] - min_lon) / span_lon * 960:.1f},{20 + (max_lat - p[1]) / span_lat * 260:.1f}"
        for p in coords
    )
    distance = max(trip["route_km"], 0.01)
    trip["soc_svg"] = " ".join(
        f"{20 + p['distance_km'] / distance * 960:.1f},{270 - p['soc'] * 2.4:.1f}"
        for p in trip["soc_profile"]
    )


def plan_trip(
    db,
    origin_address,
    destination_address,
    vehicle,
    start_percent,
    reserve_percent,
    max_detour_km,
    geocoder_url=None,
    router_url=None,
    waypoints=None,
    round_trip=False,
    objective="fastest",
    avoid_tolls=False,
    consumption_mode="mixed",
    extra_consumption_pct=0,
    required_station_ids=None,
    avoided_station_ids=None,
    return_start_percent=90,
):
    vehicle = dict(vehicle)
    required_station_ids = {int(value) for value in (required_station_ids or [])}
    avoided_station_ids = {int(value) for value in (avoided_station_ids or [])}
    clean_origin_addr = " ".join((origin_address or "").split())
    clean_dest_addr = " ".join((destination_address or "").split())
    origin = {**geocode_india(origin_address, geocoder_url), "input_address": clean_origin_addr}
    destination = {
        **geocode_india(destination_address, geocoder_url),
        "input_address": clean_dest_addr,
    }
    waypoint_addresses = [
        " ".join(line.split()) for line in (waypoints or []) if line.strip()
    ]
    if len(waypoint_addresses) > 4:
        raise ValueError("Use no more than four intermediate stops.")
    resolved = [
        {**geocode_india(address, geocoder_url), "input_address": address}
        for address in waypoint_addresses
    ]
    points = [(p["longitude"], p["latitude"]) for p in resolved]
    route = road_route(
        (origin["longitude"], origin["latitude"]),
        (destination["longitude"], destination["latitude"]),
        router_url,
        points,
        avoid_tolls,
    )
    if objective not in ("fastest", "fewest_stops", "lowest_reported_cost"):
        raise ValueError("Choose a supported trip objective.")
    health = float(vehicle.get("battery_health_pct") or 100)
    base_efficiency = vehicle.get("real_world_wh_per_km") or 180
    if consumption_mode == "city" and vehicle.get("city_wh_per_km"):
        base_efficiency = vehicle["city_wh_per_km"]
    elif consumption_mode == "highway" and vehicle.get("highway_wh_per_km"):
        base_efficiency = vehicle["highway_wh_per_km"]
    adjustment = float(extra_consumption_pct)
    if not 0 <= adjustment <= 50 or not 50 <= health <= 100:
        raise ValueError("Check battery health and trip consumption adjustment.")
    efficiency = float(base_efficiency) * (1 + adjustment / 100)
    plans = []
    failures = []
    for alternative in route.get("alternatives", [route]):
        try:
            plan = _plan_on_route(
                db,
                origin,
                destination,
                resolved,
                alternative,
                vehicle,
                start_percent,
                reserve_percent,
                max_detour_km,
                objective,
                avoid_tolls,
                efficiency,
                router_url,
                required_station_ids,
                avoided_station_ids,
            )
            stop_ids = {int(stop["station"]["id"]) for stop in plan["stops"]}
            if required_station_ids - stop_ids:
                failures.append(
                    "This route does not include every required station. Widen the station corridor or choose another route."
                )
                continue
            plans.append(plan)
        except RuntimeError as exc:
            failures.append(str(exc))
    if not plans:
        raise RuntimeError(
            failures[0] if failures else "No feasible trip route was found."
        )
    key = (
        (lambda p: p["total_min"])
        if objective == "fastest"
        else (lambda p: (len(p["stops"]), p["total_min"]))
        if objective == "fewest_stops"
        else (
            lambda p: (
                p["reported_cost"] if p["reported_cost"] is not None else math.inf,
                p["total_min"],
            )
        )
    )
    trip = min(plans, key=key)
    trip.update(
        {
            "objective": objective,
            "objective_label": {
                "fastest": "Fastest estimated trip",
                "fewest_stops": "Fewest charging stops",
                "lowest_reported_cost": "Lowest reported charging cost",
            }[objective],
            "route_alternatives": len(plans),
            "consumption_mode": consumption_mode,
            "battery_health_pct": health,
            "extra_consumption_pct": adjustment,
            "avoid_tolls": avoid_tolls,
            "toll_avoidance_applied": trip.get("toll_avoidance_applied", True),
        }
    )
    if round_trip:
        outbound = trip
        return_start_percent = float(return_start_percent)
        if not reserve_percent < return_start_percent <= 100:
            raise ValueError(
                "Destination charge target must be above the reserve and at most 100%."
            )
        return_departure = max(outbound["end_percent"], return_start_percent)
        destination_charge_kwh = max(
            0.0,
            (return_departure - outbound["end_percent"])
            * float(vehicle["battery_kwh"])
            * (health / 100)
            / 100,
        )
        destination_charge_min = (
            destination_charge_kwh / (float(vehicle["max_power_kw"]) * 0.9) * 60
        )
        outbound_end_percent = outbound["end_percent"]
        returned = plan_trip(
            db,
            destination_address,
            origin_address,
            vehicle,
            return_departure,
            reserve_percent,
            max_detour_km,
            geocoder_url,
            router_url,
            list(reversed(waypoint_addresses)),
            False,
            objective,
            avoid_tolls,
            consumption_mode,
            extra_consumption_pct,
            required_station_ids,
            avoided_station_ids,
        )
        offset = outbound["route_km"]
        for stop in outbound["stops"]:
            stop["direction"] = "Outbound"
        for stop in returned["stops"]:
            stop["direction"] = "Return"
        outbound["stops"] += returned["stops"]
        outbound["route_km"] += returned["route_km"]
        outbound["estimated_drive_min"] += returned["estimated_drive_min"]
        outbound["charge_min"] += returned["charge_min"] + destination_charge_min
        outbound["total_min"] += returned["total_min"] + destination_charge_min
        outbound["end_percent"] = returned["end_percent"]
        outbound["return_leg"] = True
        outbound["round_trip"] = True
        outbound["destination_charge"] = {
            "from_percent": outbound_end_percent,
            "to_percent": return_departure,
            "energy_kwh": destination_charge_kwh,
            "charge_min": destination_charge_min,
        }
        outbound["toll_avoidance_applied"] = outbound[
            "toll_avoidance_applied"
        ] and returned.get("toll_avoidance_applied", True)
        outbound["reported_cost"] = (
            outbound["reported_cost"] + returned["reported_cost"]
            if destination_charge_kwh == 0
            and outbound["reported_cost"] is not None
            and returned["reported_cost"] is not None
            else None
        )
        outbound["directions_url"] += " / " + returned["directions_url"]
        if destination_charge_kwh > 0:
            outbound["soc_profile"].append(
                {
                    "distance_km": offset,
                    "soc": return_departure,
                    "kind": "destination charge",
                }
            )
        outbound["soc_profile"] += [
            {**item, "distance_km": item["distance_km"] + offset}
            for item in returned["soc_profile"][1:]
        ]
        outbound["route_coordinates"] += returned["route_coordinates"][1:]
        outbound["direction_points"] += returned["direction_points"][1:]
        outbound["direction_nodes"] += returned["direction_nodes"][1:]
        outbound.update(build_google_maps_directions(outbound["direction_nodes"]))
        _svg_profile(outbound)
        return outbound
    trip["return_leg"] = False
    trip["round_trip"] = False
    _svg_profile(trip)
    return trip
