"""Exercise all public JSON algorithm contracts against the compiled binary."""

import json
import subprocess
import sys


def run(binary, payload):
    process = subprocess.run(
        [binary], input=json.dumps(payload), text=True, capture_output=True, timeout=5
    )
    if process.returncode:
        raise RuntimeError(process.stderr or process.stdout)
    result = json.loads(process.stdout)
    if not result.get("success"):
        raise RuntimeError(result)
    return result


if __name__ == "__main__":
    exe = sys.argv[1] if len(sys.argv) > 1 else "build/chargeflow_engine.exe"
    graph = {
        "source": 0,
        "destination": 2,
        "nodes": [
            {"id": 0, "x": 0, "y": 0},
            {"id": 1, "x": 1, "y": 0},
            {"id": 2, "x": 2, "y": 0},
        ],
        "edges": [
            {"from": 0, "to": 1, "weight": 1.2},
            {"from": 1, "to": 2, "weight": 1.2},
        ],
    }
    for alg in ("dijkstra", "astar"):
        result = run(exe, dict(graph, algorithm=alg))
        assert result["distance"] == 2.4 and result["path"] == [0, 1, 2]
    result = run(
        exe,
        {
            "algorithm": "schedule",
            "ports": [{"id": 3, "power": 50}],
            "requests": [
                {"id": 1, "start": 0, "deadline": 5, "duration": 2, "power": 20}
            ],
        },
    )
    assert result["allocated"] == 1
    result = run(
        exe,
        {
            "algorithm": "min_cost_flow",
            "stations": [{"id": 7, "capacity": 1}],
            "demands": [{"id": 2, "energy": 5, "costs": [3], "compatible": [True]}],
        },
    )
    assert result["feasible"] and result["assignments"][0]["station"] == 7
    result = run(
        exe,
        {
            "algorithm": "energy_schedule",
            "slots": [
                {"id": 0, "capacity": 10, "price": 4},
                {"id": 1, "capacity": 10, "price": 1},
            ],
            "vehicles": [{"id": 1, "energy": 8, "deadline_slot": 1, "max_power": 5}],
        },
    )
    assert (
        result["completed"] == 1 and result["optimized_cost"] < result["baseline_cost"]
    )
    result = run(
        exe,
        {
            "algorithm": "recommend",
            "items": [
                {
                    "distance": 2,
                    "wait": 0,
                    "price": 5,
                    "duration": 1,
                    "compatible": False,
                },
                {
                    "distance": 1,
                    "wait": 0,
                    "price": 3,
                    "duration": 1,
                    "compatible": True,
                },
            ],
        },
    )
    assert result["items"][0]["index"] == 1
    print("C++ JSON contract checks passed for six algorithms.")
