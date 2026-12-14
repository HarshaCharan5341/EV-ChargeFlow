"""Run repeatable path comparisons through the actual compiled engine."""

import json
import random
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
engine = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else root / "build" / "chargeflow_engine.exe"
)
if not engine.is_file():
    raise SystemExit(f"Build C++ engine first: {engine}")
for size in (100, 500, 1000, 5000, 10000):
    rng = random.Random(417 + size)
    nodes = [{"id": i, "x": float(i), "y": 0.0} for i in range(size)]
    edges = []
    for i in range(size - 1):
        edges.append({"from": i, "to": i + 1, "weight": 1.18})
    for _ in range(size):
        a, b = rng.sample(range(size), 2)
        edges.append({"from": a, "to": b, "weight": abs(a - b) * 1.18})
    for alg in ("dijkstra", "astar"):
        data = json.dumps(
            {
                "algorithm": alg,
                "source": 0,
                "destination": size - 1,
                "nodes": nodes,
                "edges": edges,
            }
        )
        start = time.perf_counter()
        p = subprocess.run(
            [str(engine)], input=data, text=True, capture_output=True, timeout=30
        )
        elapsed = (time.perf_counter() - start) * 1000
        result = json.loads(p.stdout)
        if p.returncode or not result.get("success"):
            raise SystemExit(result)
        print(
            json.dumps(
                {
                    "nodes": size,
                    "algorithm": alg,
                    "wall_ms": round(elapsed, 3),
                    "engine_ms": round(result["elapsed_ms"], 3),
                    "expanded": result["expanded_nodes"],
                    "distance": result["distance"],
                }
            )
        )
