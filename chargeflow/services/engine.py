import json
import subprocess
from pathlib import Path

from flask import current_app


def run_engine(payload):
    root = Path(__file__).resolve().parents[2]
    configured = current_app.config.get("ENGINE")
    candidates = [Path(configured)] if configured else []
    candidates += [
        root / "build" / "chargeflow_engine",
        root / "build" / "Release" / "chargeflow_engine.exe",
        root / "build" / "chargeflow_engine.exe",
    ]
    executable = next((p.resolve() for p in candidates if p.is_file()), None)
    if not executable:
        raise RuntimeError(
            "C++ engine is not built. Follow the build steps in README.md."
        )
    if payload.get("algorithm") not in {
        "dijkstra",
        "astar",
        "recommend",
        "schedule",
        "min_cost_flow",
        "energy_schedule",
    }:
        raise ValueError("Unsupported algorithm")
    raw = json.dumps(payload, separators=(",", ":"))
    if len(raw) > 8_000_000:
        raise ValueError("Algorithm input is too large")
    try:
        done = subprocess.run(
            [str(executable)],
            input=raw,
            text=True,
            capture_output=True,
            timeout=8,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("C++ engine timed out while processing the request") from exc
    except OSError as exc:
        raise RuntimeError("C++ engine could not be started") from exc
    if done.returncode:
        raise RuntimeError("C++ engine failed safely")
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("C++ engine returned an invalid response") from exc
    if not isinstance(result, dict) or "success" not in result:
        raise RuntimeError("C++ engine response has an invalid shape")
    if result.get("success") is not True:
        raise RuntimeError(
            str(result.get("error") or "C++ engine rejected the request")
        )
    return result
