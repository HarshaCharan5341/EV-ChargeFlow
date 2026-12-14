from urllib.parse import parse_qs, urlparse

import pytest
from flask import render_template

from chargeflow import create_app
from chargeflow.services import trip_planner
from database import get_db


@pytest.fixture
def planner_context(tmp_path, monkeypatch):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "planner-test",
            "DATABASE": str(tmp_path / "planner.sqlite3"),
        }
    )
    route_state = {}
    addresses = {
        "origin": {"label": "Origin, Telangana", "longitude": 78.0, "latitude": 17.4},
        "destination": {
            "label": "Destination, Andhra Pradesh",
            "longitude": 79.0,
            "latitude": 17.4,
        },
        "midpoint": {"label": "Midpoint, India", "longitude": 78.25, "latitude": 17.4},
    }

    def geocode(address, _base=None):
        key = address.casefold()
        if "origin" in key:
            return addresses["origin"]
        if "midpoint" in key:
            return addresses["midpoint"]
        return addresses["destination"]

    def road_route(origin, destination, _base=None, waypoints=None, avoid_tolls=False):
        coords = [origin, *(waypoints or []), destination]
        route = {"distance_m": 400_000, "duration_s": 14_400, "coordinates": coords}
        route_state["waypoints"] = list(waypoints or [])
        return {**route, "alternatives": [route], "toll_avoidance_applied": avoid_tolls}

    def road_matrix(points, _base=None, avoid_tolls=False):
        origin = route_state.get("origin", 78.0)
        destination = route_state.get("destination", 79.0)
        # The planner calls the route provider immediately before the table provider.
        # Endpoints are identifiable by their geographic coordinates in this fixture.
        if points and points[0][0] > points[-1][0]:
            origin, destination = 79.0, 78.0
        span = destination - origin
        positions = [(point[0] - origin) / span * 400_000 for point in points]
        distances = [[abs(a - b) for b in positions] for a in positions]
        durations = [[distance / 1000 * 60 for distance in row] for row in distances]
        return distances, durations, avoid_tolls

    # Keep the optimizer real; only deterministic external geocoder/router responses are replaced.
    monkeypatch.setattr(trip_planner, "geocode_india", geocode)
    monkeypatch.setattr(trip_planner, "road_route", road_route)
    monkeypatch.setattr(trip_planner, "road_matrix", road_matrix)
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO map_stations(source_id,name,operator,city,latitude,longitude,connectors_text,max_power_kw,pricing,data_sources) VALUES('planner:charger','Mid-route charger','Test CPO','Hyderabad',17.4,78.5,'CCS2@100kW',100,'Rs 10/kWh','test fixture')"
        )
        station = dict(
            db.execute(
                "SELECT * FROM map_stations WHERE source_id='planner:charger'"
            ).fetchone()
        )
        yield app, db, station, addresses


def make_vehicle(**overrides):
    vehicle = {
        "battery_kwh": 60,
        "battery_health_pct": 100,
        "real_world_wh_per_km": 200,
        "city_wh_per_km": 220,
        "highway_wh_per_km": 190,
        "max_power_kw": 100,
        "connector": "CCS",
    }
    vehicle.update(overrides)
    return vehicle


def plan(db, vehicle=None, **overrides):
    values = {"start_percent": 90, "reserve_percent": 15, "max_detour_km": 20}
    values.update(overrides)
    return trip_planner.plan_trip(
        db, "Origin", "Destination", vehicle or make_vehicle(), **values
    )


def test_actual_optimizer_selects_compatible_station_and_preserves_reserve(
    planner_context,
):
    _app, db, station, _addresses = planner_context
    result = plan(db)
    assert result["route_km"] == pytest.approx(400)
    assert result["current_range_km"] == pytest.approx(225)
    assert result["full_range_km"] == pytest.approx(255)
    assert [stop["station"]["id"] for stop in result["stops"]] == [station["id"]]
    assert result["end_percent"] >= result["reserve_percent"]
    assert result["stops"][0]["charge_min"] > 0
    assert result["soc_profile"][0]["kind"] == "start"
    assert result["soc_profile"][-1]["kind"] == "destination"


def test_actual_optimizer_honors_required_and_avoided_station_ids(planner_context):
    _app, db, station, _addresses = planner_context
    required = plan(db, required_station_ids={station["id"]})
    assert required["stops"][0]["station"]["id"] == station["id"]
    with pytest.raises(RuntimeError, match="No feasible charging plan"):
        plan(db, avoided_station_ids={station["id"]})


def test_actual_optimizer_handles_waypoints_and_objectives(planner_context):
    _app, db, station, _addresses = planner_context
    fastest = plan(db, waypoints=["Midpoint"], objective="fewest_stops")
    assert fastest["objective"] == "fewest_stops"
    assert fastest["waypoints"][0]["label"] == "Midpoint, India"
    assert fastest["route_alternatives"] == 1
    cheapest = plan(db, objective="lowest_reported_cost")
    assert cheapest["reported_cost"] is not None
    assert cheapest["stops"][0]["station"]["id"] == station["id"]


def test_actual_planner_applies_vehicle_health_and_city_load_adjustment(
    planner_context,
):
    _app, db, _station, _addresses = planner_context
    result = plan(
        db,
        make_vehicle(battery_kwh=70, battery_health_pct=90),
        start_percent=100,
        consumption_mode="city",
        extra_consumption_pct=10,
    )
    assert result["consumption"] == pytest.approx(242)
    assert result["battery_health_pct"] == 90
    assert result["extra_consumption_pct"] == 10
    assert result["current_range_km"] == pytest.approx(70 * 0.9 * 0.85 * 1000 / 242)


def test_actual_round_trip_accounts_for_destination_recharge(planner_context):
    _app, db, _station, _addresses = planner_context
    result = plan(db, round_trip=True, return_start_percent=90)
    assert result["round_trip"] is True
    assert result["route_km"] == pytest.approx(800)
    assert result["destination_charge"]["energy_kwh"] > 0
    assert result["destination_charge"]["to_percent"] == 90
    assert result["charge_min"] >= result["destination_charge"]["charge_min"]


def test_actual_planner_rejects_invalid_charge_and_objective(planner_context):
    _app, db, _station, _addresses = planner_context
    with pytest.raises(ValueError, match="greater than the reserve"):
        plan(db, start_percent=15, reserve_percent=15)
    with pytest.raises(ValueError, match="supported trip objective"):
        plan(db, objective="cheapest-magic")


def test_google_maps_segments_preserve_every_ordered_charging_stop():
    labels = ["Origin", *(f"Charging stop {index}" for index in range(1, 13)), "Destination"]
    nodes = [
        {
            "query": f"{17 + index / 100:.6f},{78 + index / 100:.6f}",
            "coord_query": f"{17 + index / 100:.6f},{78 + index / 100:.6f}",
            "label": label,
        }
        for index, label in enumerate(labels)
    ]

    result = trip_planner.build_google_maps_directions(nodes)
    segments = result["directions_segments"]
    assert result["directions_error"] is None
    assert len(segments) == 2
    assert len(result["mobile_directions_segments"]) > len(segments)

    journey = [segments[0]["from_label"]]
    for index, segment in enumerate(segments):
        if index:
            assert journey[-1] == segment["from_label"]
        journey.extend(segment["stops"])
        journey.append(segment["to_label"])
        assert segment["url"].startswith("https://www.google.com/maps/dir/?")
    assert journey == labels

    first_query = urlparse(segments[0]["url"]).query
    params = parse_qs(first_query)
    assert params["origin"] == [nodes[0]["query"]]
    assert params["destination"] == [nodes[10]["query"]]
    assert params["waypoints"] == ["|".join(node["query"] for node in nodes[1:10])]


def test_google_maps_navigation_reports_invalid_coordinates():
    result = trip_planner.build_google_maps_directions(
        [
            {"query": "Origin", "coord_query": "17,78", "label": "Origin"},
            None,
            {"query": "Destination", "coord_query": "18,79", "label": "Destination"},
        ]
    )
    assert result["directions_url"] is None
    assert result["directions_segments"] == []
    assert "missing or invalid coordinates" in result["directions_error"]


def test_trip_result_exposes_following_google_maps_segments(planner_context):
    app, db, _station, _addresses = planner_context
    trip = plan(db)
    labels = ["Origin", *(f"Charging stop {index}" for index in range(1, 13)), "Destination"]
    nodes = [
        {
            "query": f"{17 + index / 100:.6f},{78 + index / 100:.6f}",
            "coord_query": f"{17 + index / 100:.6f},{78 + index / 100:.6f}",
            "label": label,
        }
        for index, label in enumerate(labels)
    ]
    trip.update(trip_planner.build_google_maps_directions(nodes))

    with app.test_request_context():
        html = render_template("_trip_result.html", trip=trip, trip_id=None)

    assert "Open route with stops" in html
    assert "This trip is split into consecutive segments" in html
    assert "Open segment 2 of 2" in html
    assert "Charging stop 11" in html and "Charging stop 12" in html
