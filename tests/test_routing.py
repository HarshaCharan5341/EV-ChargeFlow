import json
from unittest.mock import patch
from urllib.error import URLError

import pytest
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from chargeflow.services.routing import driving_table
from database import get_db


class FakeResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return json.dumps(self.payload).encode()


def test_osrm_table_response_maps_to_distance_and_time():
    with patch(
        "chargeflow.services.routing.urlopen",
        return_value=FakeResponse(
            {"code": "Ok", "distances": [[12000]], "durations": [[900]]}
        ),
    ) as request:
        assert driving_table((78.4, 17.3), [(78.5, 17.4)], "https://router.test") == [
            (12000, 900)
        ]
    assert (
        "/table/v1/driving/78.400000,17.300000;78.500000,17.400000"
        in request.call_args.args[0].full_url
    )


def test_road_route_parses_alternatives_and_toll_fallback():
    from chargeflow.services import routing

    response = {
        "code": "Ok",
        "routes": [
            {
                "distance": 1000,
                "duration": 100,
                "geometry": {"coordinates": [[78, 17], [78.1, 17]]},
            }
        ],
    }
    with (
        patch.object(routing, "_throttle_route"),
        patch.object(
            routing,
            "_get_json",
            side_effect=[RuntimeError("HTTP 400 unsupported exclude"), response],
        ) as get_json,
    ):
        route = routing.road_route(
            (78, 17), (78.1, 17), "https://router.test", avoid_tolls=True
        )
    assert route["distance_m"] == 1000 and route["alternatives"][0]["duration_s"] == 100
    assert route["toll_avoidance_applied"] is False
    assert "exclude" not in get_json.call_args.args[0]
    assert "alternatives=false" in get_json.call_args.args[0]


def test_road_matrix_validates_dimensions_and_returns_toll_support():
    from chargeflow.services import routing

    points = [(78.0, 17.0), (78.1, 17.0)]
    payload = {
        "code": "Ok",
        "distances": [[0, 12000], [12000, 0]],
        "durations": [[0, 900], [900, 0]],
    }
    with (
        patch.object(routing, "_throttle_route"),
        patch.object(routing, "_get_json", return_value=payload),
    ):
        distances, durations, toll = routing.road_matrix(points, "https://router.test")
    assert distances[0][1] == 12000 and durations[0][1] == 900 and toll is False
    with pytest.raises(ValueError):
        routing.road_matrix([(181, 0), (0, 0)], "https://router.test")


def test_map_service_network_and_invalid_json_fail_with_safe_errors():
    from chargeflow.services import routing

    with patch.object(routing, "urlopen", side_effect=URLError("offline")):
        with pytest.raises(RuntimeError, match="temporarily unavailable"):
            routing._get_json("https://router.test/route")

    class InvalidResponse(FakeResponse):
        def read(self, _limit):
            return b"not-json"

    with patch.object(routing, "urlopen", return_value=InvalidResponse({})):
        with pytest.raises(RuntimeError, match="invalid data"):
            routing._get_json("https://router.test/route")


def test_address_trip_plan_renders_optimized_operator_stops(tmp_path, monkeypatch):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "DATABASE": str(tmp_path / "real-route.sqlite3"),
        }
    )
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('route-driver','route@example.test',?,'driver')",
            (generate_password_hash("long-test-password"),),
        )
        db.execute(
            "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(1,'Test EV',60,50,80,100,'CCS')"
        )
        db.execute(
            "INSERT INTO map_stations(source_id,name,operator,city,latitude,longitude,connectors_text,max_power_kw,pricing,source_url,data_sources) VALUES('route:1','Real Test Charger','Example Charge','Hyderabad',17.4,78.5,'CCS2@50kW',50,'Rs 20/kWh','https://operator.example/charge','Operator listing')"
        )
        station = dict(
            db.execute(
                "SELECT * FROM map_stations WHERE source_id='route:1'"
            ).fetchone()
        )
    trip = {
        "origin": {"label": "Hyderabad"},
        "destination": {"label": "Vijayawada"},
        "route_km": 275,
        "estimated_drive_min": 240,
        "charge_min": 25,
        "total_min": 265,
        "current_range_km": 180,
        "full_range_km": 300,
        "reserve_percent": 15,
        "start_percent": 80,
        "end_percent": 35,
        "consumption": 180,
        "directions_url": "https://www.openstreetmap.org/directions",
        "stops": [
            {
                "station": {**station, "route_power_kw": 50},
                "distance_from_previous_km": 150,
                "drive_min": 130,
                "charge_kwh": 25,
                "charge_min": 25,
                "arrival_percent": 17,
                "reported_cost": None,
            }
        ],
        "reported_cost": None,
        "objective": "fastest",
        "objective_label": "Fastest estimated trip",
        "route_alternatives": 1,
        "consumption_mode": "mixed",
        "battery_health_pct": 100,
        "extra_consumption_pct": 0,
        "avoid_tolls": False,
        "toll_avoidance_applied": True,
        "route_svg": "20,150 980,150",
        "soc_svg": "20,78 500,230 980,150",
        "soc_profile": [
            {"distance_km": 0, "soc": 80, "kind": "start"},
            {"distance_km": 275, "soc": 35, "kind": "destination"},
        ],
        "route_coordinates": [[78, 17], [79, 17]],
        "direction_points": [[78, 17], [79, 17]],
        "waypoints": [],
        "return_leg": False,
        "round_trip": False,
    }
    monkeypatch.setattr("chargeflow.routes.plan_trip", lambda *args, **kwargs: trip)
    client = app.test_client()
    login = client.get("/login")
    token = login.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert (
        client.post(
            "/login",
            data={
                "csrf_token": token,
                "username": "route-driver",
                "password": "long-test-password",
            },
        ).status_code
        == 302
    )
    page = client.get("/recommendations")
    token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    result = client.post(
        "/recommendations",
        data={
            "csrf_token": token,
            "origin_address": "Hyderabad",
            "destination_address": "Vijayawada",
            "vehicle_id": "1",
            "start_percent": "80",
            "reserve_percent": "15",
            "max_detour_km": "20",
        },
    )
    assert (
        result.status_code == 200
        and b"275 km" in result.data
        and b"Real Test Charger" in result.data
        and b"25 min" in result.data
    )
    assert (
        b"Continue to operator" in client.get(f"/india-stations/{station['id']}").data
    )
    assert client.get("/book/1").status_code == 410
    with app.app_context():
        trip_id = get_db().execute("SELECT id FROM trip_plans").fetchone()[0]
    assert b"275 km" in client.get(f"/trips/{trip_id}").data
    gpx = client.get(f"/trips/{trip_id}/export.gpx")
    assert gpx.status_code == 200 and b"<gpx" in gpx.data and b"rtept" in gpx.data
    saved = client.get(f"/trips/{trip_id}")
    token = saved.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert (
        client.post(f"/trips/{trip_id}/share", data={"csrf_token": token}).status_code
        == 302
    )
    with app.app_context():
        share_token = (
            get_db()
            .execute("SELECT share_token FROM trip_plans WHERE id=?", (trip_id,))
            .fetchone()[0]
        )
    assert client.get(f"/shared-trip/{share_token}").status_code == 200
