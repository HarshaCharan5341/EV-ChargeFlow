"""Thin, bounded adapter for an OSRM-compatible driving table service."""

import json
import os
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

_lock = threading.Lock()
_next_request = 0.0
_geocode_lock = threading.Lock()
_next_geocode = 0.0
_geocode_cache = {}


def _get_json(url, timeout=15):
    req = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "EV-ChargeFlow/1.0 (India EV trip planner)",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as response:
            if response.status != 200:
                raise RuntimeError("A map service returned an error.")
            payload = json.loads(response.read(4_000_000))
            if not isinstance(payload, dict):
                raise RuntimeError("A map service returned an invalid response shape.")
            return payload
    except HTTPError as exc:
        detail = ""
        try:
            body = exc.read(4096).decode("utf-8", "replace")
            parsed = json.loads(body)
            detail = str(parsed.get("message") or parsed.get("error") or "")[:220]
        except (ValueError, AttributeError):
            pass
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"A map service returned HTTP {exc.code}{suffix}.") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(
            "A map service is temporarily unavailable. Try again shortly."
        ) from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("A map service returned invalid data.") from exc


def _throttle_route():
    global _next_request
    with _lock:
        pause = _next_request - time.monotonic()
        if pause > 0:
            time.sleep(pause)
        _next_request = time.monotonic() + 1.05


def geocode_india(address, base_url=None):
    """Resolve one India address via Photon; public demo use stays occasional."""
    global _next_geocode
    address = " ".join((address or "").split())
    if len(address) < 3 or len(address) > 180:
        raise ValueError("Enter a full starting and destination address.")
    key = address.casefold()
    with _geocode_lock:
        if key in _geocode_cache:
            return _geocode_cache[key]
        pause = _next_geocode - time.monotonic()
        if pause > 0:
            time.sleep(pause)
        _next_geocode = time.monotonic() + 1.05
    endpoint = (
        base_url or os.environ.get("GEOCODER_URL") or "https://photon.komoot.io"
    ).rstrip("/")
    query = urlencode(
        {"q": address, "limit": 1, "lang": "en", "bbox": "68.1,6.4,97.5,37.7"}
    )
    payload = _get_json(f"{endpoint}/api/?{query}")
    features = payload.get("features") or []
    if not features:
        raise RuntimeError(f"Could not find an Indian location for: {address}")
    feature = features[0]
    coords = feature.get("geometry", {}).get("coordinates", [])
    if len(coords) < 2:
        raise RuntimeError("Address lookup returned no usable coordinates.")
    lon, lat = float(coords[0]), float(coords[1])
    if not (68 <= lon <= 98.5 and 6 <= lat <= 38.5):
        raise RuntimeError("Address lookup did not resolve to a location in India.")
    props = feature.get("properties", {})
    label = ", ".join(
        str(props[k]) for k in ("name", "city", "state", "country") if props.get(k)
    )
    result = {"latitude": lat, "longitude": lon, "label": label or address}
    with _geocode_lock:
        if len(_geocode_cache) >= 1024:
            _geocode_cache.clear()
        _geocode_cache[key] = result
    return result


def road_route(origin, destination, base_url=None, waypoints=None, avoid_tolls=False):
    """Get actual driving geometry, distance and duration for lon/lat points."""
    endpoint = (
        base_url
        or os.environ.get("ROUTE_ENGINE_URL")
        or "https://router.project-osrm.org"
    ).rstrip("/")
    coords = ";".join(
        f"{lon:.6f},{lat:.6f}" for lon, lat in [origin, *(waypoints or []), destination]
    )
    params = {
        "overview": "simplified",
        "geometries": "geojson",
        "steps": "false",
        "alternatives": "2",
    }
    if avoid_tolls:
        params["exclude"] = "toll"
    query = urlencode(params)
    _throttle_route()
    toll_applied = avoid_tolls
    try:
        payload = _get_json(f"{endpoint}/route/v1/driving/{coords}?{query}")
    except RuntimeError as exc:
        if "HTTP 400" not in str(exc):
            raise
        # Public OSRM instances often disable optional alternatives or toll filters.
        params.pop("exclude", None)
        params["alternatives"] = "false"
        query = urlencode(params)
        if avoid_tolls:
            toll_applied = False
        _throttle_route()
        payload = _get_json(f"{endpoint}/route/v1/driving/{coords}?{query}")
    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise RuntimeError("No drivable road route was found between these addresses.")
    alternatives = []
    for route in payload["routes"]:
        geometry = route.get("geometry", {}).get("coordinates") or []
        if len(geometry) >= 2:
            alternatives.append(
                {
                    "distance_m": float(route["distance"]),
                    "duration_s": float(route["duration"]),
                    "coordinates": geometry,
                }
            )
    if not alternatives:
        raise RuntimeError("Road routing returned no route geometry.")
    alternatives = alternatives[:3]
    return {
        **alternatives[0],
        "alternatives": alternatives,
        "toll_avoidance_applied": toll_applied,
    }


def road_matrix(points, base_url=None, avoid_tolls=False):
    """Return full road distance and duration matrices for endpoints, chargers and waypoints."""
    if len(points) < 2 or len(points) > 46:
        raise ValueError(
            "Trip optimization accepts at most 40 chargers and four waypoints."
        )
    for lon, lat in points:
        if not (-180 <= lon <= 180 and -85 <= lat <= 85):
            raise ValueError("Route coordinates are outside supported bounds.")
    endpoint = (
        base_url
        or os.environ.get("ROUTE_ENGINE_URL")
        or "https://router.project-osrm.org"
    ).rstrip("/")
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in points)
    indexes = ";".join(str(i) for i in range(len(points)))
    params = {
        "sources": indexes,
        "destinations": indexes,
        "annotations": "distance,duration",
    }
    if avoid_tolls:
        params["exclude"] = "toll"
    query = urlencode(params)
    _throttle_route()
    toll_applied = avoid_tolls
    try:
        payload = _get_json(f"{endpoint}/table/v1/driving/{coords}?{query}", timeout=20)
    except RuntimeError as exc:
        if not avoid_tolls or "HTTP 400" not in str(exc):
            raise
        params.pop("exclude", None)
        query = urlencode(params)
        toll_applied = False
        _throttle_route()
        payload = _get_json(f"{endpoint}/table/v1/driving/{coords}?{query}", timeout=20)
    if payload.get("code") != "Ok":
        raise RuntimeError(
            "Road service could not compare the candidate charging stops."
        )
    distances = payload.get("distances") or []
    durations = payload.get("durations") or []
    if (
        len(distances) != len(points)
        or len(durations) != len(points)
        or any(len(row) != len(points) for row in distances + durations)
    ):
        raise RuntimeError("Road service returned an incomplete trip comparison.")
    return distances, durations, toll_applied


def driving_table(origin, destinations, base_url=None):
    """Return (distance metres, duration seconds) for one origin to <=50 points."""
    global _next_request
    if not destinations or len(destinations) > 50:
        raise ValueError("Route lookup accepts between 1 and 50 destinations.")
    points = [origin] + destinations
    for lon, lat in points:
        if not (-180 <= lon <= 180 and -85 <= lat <= 85):
            raise ValueError("Route coordinates are outside supported bounds.")
    endpoint = (
        base_url
        or os.environ.get("ROUTE_ENGINE_URL")
        or "https://router.project-osrm.org"
    ).rstrip("/")
    coordinates = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in points)
    query = urlencode(
        {
            "sources": "0",
            "destinations": ";".join(str(i) for i in range(1, len(points))),
            "annotations": "distance,duration",
        }
    )
    req = Request(
        f"{endpoint}/table/v1/driving/{coordinates}?{query}",
        headers={
            "Accept": "application/json",
            "User-Agent": "EV-ChargeFlow/1.0 (open-data route finder)",
        },
    )
    _throttle_route()
    try:
        with urlopen(req, timeout=12) as response:
            if response.status != 200:
                raise RuntimeError("Road routing service returned an error.")
            payload = json.loads(response.read(2_000_000))
    except HTTPError as exc:
        raise RuntimeError(f"Road routing service returned HTTP {exc.code}.") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(
            "Road routing service is temporarily unavailable. Try again shortly."
        ) from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Road routing service returned invalid data.") from exc
    if payload.get("code") != "Ok":
        raise RuntimeError("A road route could not be calculated for this search area.")
    distances = (payload.get("distances") or [[]])[0]
    durations = (payload.get("durations") or [[]])[0]
    if len(distances) != len(destinations) or len(durations) != len(destinations):
        raise RuntimeError(
            "Road routing response did not match the requested stations."
        )
    return [
        (d, t) if d is not None and t is not None else (None, None)
        for d, t in zip(distances, durations)
    ]
