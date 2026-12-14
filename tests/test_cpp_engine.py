import json
import subprocess
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from chargeflow import create_app
from chargeflow.services.engine import run_engine
from database import get_db


@pytest.fixture
def engine_app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "cpp-test",
            "DATABASE": str(tmp_path / "engine.sqlite3"),
        }
    )
    return app


def invoke(app, payload):
    with app.app_context():
        return run_engine(payload)


def cli_executable():
    root = Path(__file__).resolve().parents[1]
    candidates = (
        root / "build" / "chargeflow_engine",
        root / "build" / "chargeflow_engine.exe",
        root / "build" / "Release" / "chargeflow_engine.exe",
    )
    executable = next((path for path in candidates if path.is_file()), None)
    assert executable is not None, "Build the C++ engine before running CLI tests"
    return executable


def test_cpp_dijkstra_and_astar_find_shortest_path(engine_app):
    graph = {
        "source": 0,
        "destination": 3,
        "nodes": [
            {"id": 0, "x": 0, "y": 0},
            {"id": 1, "x": 1, "y": 0},
            {"id": 2, "x": 0, "y": 1},
            {"id": 3, "x": 3, "y": 0},
        ],
        "edges": [
            {"from": 0, "to": 1, "weight": 1},
            {"from": 1, "to": 3, "weight": 2},
            {"from": 0, "to": 2, "weight": 1},
            {"from": 2, "to": 3, "weight": 4},
        ],
    }
    for algorithm in ("dijkstra", "astar"):
        result = invoke(engine_app, {**graph, "algorithm": algorithm})
        assert result["success"] is True
        assert result["reachable"] is True
        assert result["distance"] == pytest.approx(3)
        assert result["path"] == [0, 1, 3]


def test_cpp_shortest_path_reports_unreachable_destination(engine_app):
    result = invoke(
        engine_app,
        {
            "algorithm": "dijkstra",
            "source": 0,
            "destination": 1,
            "nodes": [{"id": 0, "x": 0, "y": 0}, {"id": 1, "x": 1, "y": 0}],
            "edges": [],
        },
    )
    assert result["success"] is True and result["reachable"] is False
    assert result["path"] == []


def test_cpp_astar_rejects_edges_that_make_its_heuristic_overestimate(engine_app):
    graph = {
        "source": 0,
        "destination": 1,
        "nodes": [{"id": 0, "x": 0, "y": 0}, {"id": 1, "x": 3, "y": 0}],
        "edges": [{"from": 0, "to": 1, "weight": 2}],
    }
    with pytest.raises(RuntimeError, match="Euclidean distance"):
        invoke(engine_app, {**graph, "algorithm": "astar"})


def test_cpp_port_scheduler_respects_intervals_and_power(engine_app):
    result = invoke(
        engine_app,
        {
            "algorithm": "schedule",
            "ports": [{"id": 9, "power": 50}],
            "requests": [
                {"id": 1, "start": 0, "deadline": 3, "duration": 2, "power": 40},
                {"id": 2, "start": 1, "deadline": 4, "duration": 2, "power": 40},
                {"id": 3, "start": 0, "deadline": 2, "duration": 1, "power": 100},
            ],
        },
    )
    assert result["allocated"] == 2
    by_id = {item["request"]: item for item in result["allocations"]}
    assert by_id[1]["start"] == 0 and by_id[1]["end"] == 2
    assert by_id[2]["start"] == 2 and by_id[2]["end"] == 4
    assert by_id[3]["allocated"] is False


def test_cpp_min_cost_flow_uses_residual_edges_for_global_assignment(engine_app):
    result = invoke(
        engine_app,
        {
            "algorithm": "min_cost_flow",
            "stations": [{"id": 10, "capacity": 1}, {"id": 20, "capacity": 1}],
            "demands": [
                {"id": 1, "energy": 1, "costs": [1, 2], "compatible": [True, True]},
                {"id": 2, "energy": 1, "costs": [1, 100], "compatible": [True, True]},
            ],
        },
    )
    assert result["feasible"] is True and result["allocated"] == 2
    assignments = {item["demand"]: item["station"] for item in result["assignments"]}
    assert assignments == {1: 20, 2: 10}
    assert result["total_cost"] == pytest.approx(3)


def test_cpp_energy_scheduler_respects_deadline_and_power(engine_app):
    result = invoke(
        engine_app,
        {
            "algorithm": "energy_schedule",
            "slots": [
                {"id": 0, "capacity": 5, "price": 10},
                {"id": 1, "capacity": 5, "price": 1},
                {"id": 2, "capacity": 5, "price": 0},
            ],
            "vehicles": [{"id": 7, "energy": 5, "deadline_slot": 1, "max_power": 5}],
        },
    )
    assert result["completed"] == 1
    assert result["optimized_cost"] == pytest.approx(5)
    assert result["baseline_cost"] == pytest.approx(50)
    assert result["plans"][0]["allocations"] == [{"slot": 1, "energy": 5, "price": 1}]


def test_cpp_recommender_ranks_compatible_items_and_handles_unknown_metrics(engine_app):
    result = invoke(
        engine_app,
        {
            "algorithm": "recommend",
            "weights": {
                "distance": 0,
                "wait": 0,
                "cost": 0,
                "duration": 0,
                "compatibility": 1,
            },
            "items": [
                {"distance": 1, "compatible": False},
                {
                    "distance": 10,
                    "compatible": True,
                    "wait_known": False,
                    "price_known": False,
                    "duration_known": False,
                },
            ],
        },
    )
    assert result["items"][0]["index"] == 1
    assert result["items"][0]["score"] == pytest.approx(100)
    assert result["items"][1]["score"] == 0
    assert result["items"][0]["components"]["wait"] is None


def test_cpp_engine_rejects_unknown_algorithm(engine_app):
    with pytest.raises(ValueError, match="Unsupported algorithm"):
        invoke(engine_app, {"algorithm": "not-an-algorithm"})


def test_cpp_engine_surfaces_algorithm_validation_errors(engine_app):
    with pytest.raises(RuntimeError, match="source or destination missing"):
        invoke(
            engine_app,
            {
                "algorithm": "dijkstra",
                "source": 0,
                "destination": 1,
                "nodes": [],
                "edges": [],
            },
        )
    with pytest.raises(RuntimeError, match="invalid edge"):
        invoke(
            engine_app,
            {
                "algorithm": "dijkstra",
                "source": 0,
                "destination": 1,
                "nodes": [{"id": 0, "x": 0, "y": 0}, {"id": 1, "x": 1, "y": 0}],
                "edges": [{"from": 0, "to": 1, "weight": -1}],
            },
        )


def test_python_adapter_rejects_oversized_engine_payload_before_spawn(engine_app):
    with pytest.raises(ValueError, match="too large"):
        invoke(
            engine_app,
            {
                "algorithm": "recommend",
                "items": [{"padding": "x" * 8_000_000}],
                "weights": {},
            },
        )


def test_cpp_cli_round_trips_python_unicode_escapes(engine_app):
    executable = cli_executable()
    payload = {
        "algorithm": "min_cost_flow",
        "stations": [],
        "demands": [
            {
                "id": "Hyderabad \u0c39\u0c48\u0c26\u0c30\u0c3e\u0c2c\u0c3e\u0c26",
                "energy": 1,
                "costs": [],
                "compatible": [],
            }
        ],
    }
    process = subprocess.run(
        [str(executable)],
        input=json.dumps(payload),
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=3,
    )
    assert process.returncode == 0
    result = json.loads(process.stdout)
    assert result["assignments"][0]["demand"] == payload["demands"][0]["id"]


@pytest.mark.parametrize(
    "raw", ["", "   ", "{", '{"algorithm":}', "[1,]", '{"x":"bad\\q"}']
)
def test_cpp_cli_returns_json_error_for_malformed_input(engine_app, raw):
    executable = cli_executable()
    process = subprocess.run(
        [str(executable)], input=raw, text=True, capture_output=True, timeout=3
    )
    result = json.loads(process.stdout)
    assert result["success"] is False and result["error"]


def test_cpp_cli_rejects_excessive_nesting_without_crashing(engine_app):
    executable = cli_executable()
    process = subprocess.run(
        [str(executable)],
        input="[" * 140 + "0" + "]" * 140,
        text=True,
        capture_output=True,
        timeout=3,
    )
    assert json.loads(process.stdout)["error"] == "JSON nesting limit exceeded"


def test_python_adapter_reports_engine_process_crash_and_timeout(
    engine_app, monkeypatch
):
    from chargeflow.services import engine

    payload = {"algorithm": "recommend", "items": [], "weights": {}}
    monkeypatch.setattr(
        engine.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], -11, "", ""),
    )
    with pytest.raises(RuntimeError, match="failed safely"):
        invoke(engine_app, payload)

    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("chargeflow_engine", 8)

    monkeypatch.setattr(engine.subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="timed out"):
        invoke(engine_app, payload)


def test_flask_admin_routes_invoke_real_cpp_algorithms(engine_app):
    with engine_app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('admin-ci','admin-ci@example.test',?,'admin')",
            (generate_password_hash("admin-password-ci"),),
        )
        db.execute(
            "INSERT INTO users(username,email,password_hash,role) VALUES('network-simulation','simulation@example.test',?,'driver')",
            (generate_password_hash("simulation-password-ci"),),
        )
        owner = db.execute(
            "SELECT id FROM users WHERE username='network-simulation'"
        ).fetchone()[0]
        db.execute(
            "INSERT INTO vehicles(owner_id,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector) VALUES(?, 'CI EV', 60, 20, 80, 50, 'CCS')",
            (owner,),
        )
        db.execute("INSERT INTO road_nodes(id,x,y) VALUES(1,0,0),(2,1,0)")
        db.execute(
            "INSERT INTO road_edges(from_node,to_node,distance,speed_kmh) VALUES(1,2,1,30)"
        )
        db.execute(
            "INSERT INTO stations(id,name,location,node_id,x,y,power_kw,price_kwh,connectors) VALUES(1,'CI Station','CI',1,0,0,50,10,'CCS')"
        )
        db.execute(
            "INSERT INTO charging_ports(station_id,port_number,power_kw,connector) VALUES(1,1,50,'CCS')"
        )
        db.execute(
            "INSERT INTO electricity_prices(station_id,starts_utc,ends_utc,price_kwh) VALUES(1,'2026-01-01T00:00:00+00:00','2026-01-01T01:00:00+00:00',10)"
        )
    client = engine_app.test_client()
    login = client.get("/login")
    token = login.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert (
        client.post(
            "/login",
            data={
                "csrf_token": token,
                "username": "admin-ci",
                "password": "admin-password-ci",
            },
        ).status_code
        == 302
    )
    assert client.get("/admin/benchmarks").status_code == 200
    for path, content in (
        ("/admin/optimization", "Assigned"),
        ("/admin/energy", "Price-priority cost"),
    ):
        page = client.get(path)
        token = page.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
        response = client.post(path, data={"csrf_token": token}, follow_redirects=True)
        assert response.status_code == 200 and content.encode() in response.data
