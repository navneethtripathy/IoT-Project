"""
CivicTwin-R — Simulated bench controls

Operator controls for the simulated nodes. They change what the software nodes do; they cannot
switch anything on a physical bench. Commands reach the MQTT simulator through a control file and an
in-process simulator directly.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from backend import config
from digital_twin.tank_twin import load_tank_definitions

logger = logging.getLogger("civictwin.bench")
router = APIRouter(prefix="/api/showcase", tags=["simulated bench"])

SIMULATOR_CONTROL_FILE = config._PROJECT_ROOT / ".run" / "simulator_control.json"
_control_lock = threading.Lock()
KEPT_COMMANDS = 20

_RUNNING = {"paused": False, "disconnected": False, "network_down": False, "sensor_fault": False}


def _bench(inflow: float, outlet: float = 1.0, level_pct: float | None = None) -> dict:
    """Same condition on every tank, scaled to each tank's design inflow, outlet and height."""
    nodes = {}
    for d in load_tank_definitions():
        params = {
            **_RUNNING,
            "inflow_override": round(d["default_q_in_cm3_s"] * inflow, 2),
            "drainage_k_override": round(d["drainage_k"] * outlet, 3),
        }
        if level_pct is not None:
            params["reset_level"] = round(d["max_height_cm"] * level_pct / 100.0, 2)
        nodes[d["node_id"]] = params
    return nodes


def _fault(node_id: str, **params) -> dict:
    nodes = {d["node_id"]: dict(_RUNNING) for d in load_tank_definitions()}
    nodes[node_id].update(params)
    return nodes


SCENARIOS = {
    "normal": lambda: _bench(1.0, level_pct=30),
    "heavy_surge": lambda: _bench(2.2),
    "drainage_obstruction": lambda: _bench(1.2, outlet=0.33),
    "warning_breach": lambda: _bench(1.6, level_pct=72),
    "critical_inundation": lambda: _bench(1.9, level_pct=87),
    "overflow": lambda: _bench(2.6, level_pct=62),
    "node1_dropout": lambda: _fault("node_01", sensor_fault=True),
    "node2_stale": lambda: _fault("node_02", disconnected=True),
    "missing_data_recovery": lambda: _bench(1.0),
    "rapid_reconnect": lambda: _fault("node_01"),
    "return_to_normal": lambda: _bench(1.0),
}
ALIASES = {
    "normal_dry": "normal", "rising_water": "heavy_surge", "drainage_blocked": "drainage_obstruction",
    "warning_water": "warning_breach", "critical_water": "critical_inundation",
    "sensor_dropout": "node1_dropout", "telemetry_stale": "node2_stale", "reconnect": "rapid_reconnect",
    "reset": "return_to_normal",
}
ACTIONS = {
    "disconnect": {"disconnected": True},
    "network_down": {"network_down": True},
    "sensor_fault": {"sensor_fault": True},
    "pause": {"paused": True},
    "resume": {"paused": False},
    "reconnect": dict(_RUNNING),
}


def _apply(request: Request, control: dict) -> None:
    internal = getattr(request.app.state, "simulator", None)
    if internal is not None:
        for node_id, params in control["nodes"].items():
            if node_id in internal.nodes:
                internal.nodes[node_id].apply_control(params)
        return
    SIMULATOR_CONTROL_FILE.parent.mkdir(parents=True, exist_ok=True)
    # The file keeps the latest commands, not just the last one, because two can arrive within one poll.
    try:
        recent = json.loads(SIMULATOR_CONTROL_FILE.read_text())["commands"]
    except (OSError, ValueError, KeyError, TypeError):
        recent = []
    last = recent[-1]["id"] if recent else 0
    recent.append({**control, "id": max(time.time_ns(), last + 1)})
    # Replace atomically: the simulator polls this file and must never read half of it.
    fd, tmp = tempfile.mkstemp(dir=SIMULATOR_CONTROL_FILE.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump({"commands": recent[-KEPT_COMMANDS:]}, f, indent=2)
    os.chmod(tmp, 0o644)  # mkstemp makes it private, but in Docker the simulator is another user
    os.replace(tmp, SIMULATOR_CONTROL_FILE)


_NEUTRAL = {"normal", "return_to_normal", "normal_dry", "reset"}
_status: dict = {"condition": None, "faults": {}, "since": None}


@router.get("/status")
def bench_status(request: Request):
    """
    What the simulated bench has been told to do, so that every page can say when readings come from an
    arranged condition. available is false when no tank follows a simulated node.
    """
    twin = getattr(request.app.state, "twin", None)
    simulated = [t for t in twin.tanks if twin.modes.mode(t) == "simulated"] if twin else []
    with _control_lock:
        out = {**_status, "faults": dict(_status["faults"])}
    return {**out, "active": bool(out["condition"] or out["faults"]), "available": bool(simulated),
            "simulated_tanks": simulated}


def _note(condition: str | None = None, faults: dict | None = None, clear: bool = False) -> None:
    if clear:
        _status.update(condition=None, faults={})
    if condition is not None:
        _status["condition"] = condition
    for node, action in (faults or {}).items():
        if action is None:
            _status["faults"].pop(node, None)
        else:
            _status["faults"][node] = action
    active = _status["condition"] or _status["faults"]
    _status["since"] = datetime.now(timezone.utc).isoformat() if active else None


@router.post("/scenario/{name}")
def trigger_showcase_scenario(request: Request, name: str):
    """Puts the simulated bench into a named condition."""
    build = SCENARIOS.get(ALIASES.get(name, name))
    if build is None:
        raise HTTPException(400, f"Unknown bench condition: {name}. Available: {', '.join(SCENARIOS)}")
    control = {"scenario": name, "timestamp": datetime.now(timezone.utc).isoformat(), "nodes": build()}
    with _control_lock:
        _apply(request, control)
        faults = {n: "sensor_fault" if p.get("sensor_fault") else "disconnect"
                  for n, p in control["nodes"].items() if p.get("sensor_fault") or p.get("disconnected")}
        only_faults = name in ("node1_dropout", "sensor_dropout", "node2_stale", "telemetry_stale")
        _note(None if name in _NEUTRAL or only_faults else ALIASES.get(name, name), faults, clear=True)
    logger.info("Simulated bench set to '%s'", name)
    return {"status": "activated", "scenario": name, "control": control}


@router.post("/node/{node_id}/{action}")
def control_showcase_node(request: Request, node_id: str, action: str):
    """Injects or clears a fault on one simulated node, or on both."""
    known = [d["node_id"] for d in load_tank_definitions()]
    targets = known if node_id in ("both", "all") else [node_id]
    if any(t not in known for t in targets):
        raise HTTPException(404, f"Unknown node '{node_id}'. Available: {', '.join(known)}")
    if action not in ACTIONS:
        raise HTTPException(400, f"Unknown node action: {action}. Available: {', '.join(ACTIONS)}")
    control = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "nodes": {t: dict(ACTIONS[action]) for t in targets},
    }
    with _control_lock:
        _apply(request, control)
        _note(faults={t: None if action in ("reconnect", "resume") else action for t in targets})
    logger.info("Simulated node %s: %s", node_id, action)
    return {"status": "applied", "node_id": node_id, "action": action, "control": control}
