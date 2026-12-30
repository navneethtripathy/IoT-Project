"""
CivicTwin-R — Simulated sensor nodes

Software stand-in for the two ESP32 nodes: tank physics, sensor noise and the edge-warning logic.
Used by scripts/mqtt_node_simulator.py over MQTT and, when ENABLE_INTERNAL_SIMULATOR=true, inside the
API process when no broker is available. Everything it emits is tagged PYTHON_SIMULATED.
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Callable, Optional

from backend import config
from digital_twin.edge_warning import EdgeWarningEvaluator
from digital_twin.model import stable_hash
from digital_twin.tank_twin import PhysicalTankModel, create_default_tanks

logger = logging.getLogger("civictwin.node_sim")

# Size of the firmware's offline ring buffer (READING_BUFFER_SIZE in node_config.h).
OFFLINE_BUFFER_SIZE = 120


class SimulatedNode:
    """One node: advances its tank, measures it with noise, and evaluates the edge alarm."""

    def __init__(
        self,
        node_id: str,
        zone_id: str,
        tank_model: PhysicalTankModel,
        seed: int = 42,
        speed_multiplier: float = 1.0,
        initial_sequence: int = 0,
    ):
        self.node_id = node_id
        self.zone_id = zone_id
        self.tank = tank_model
        self.rng = random.Random(seed + stable_hash(node_id))
        self.sequence = initial_sequence
        self.is_paused = False          # freezes the simulation itself
        self.is_disconnected = False    # node without power: the tank carries on, readings are lost
        self.network_down = False       # node running without a link: readings are buffered
        self.sensor_fault = False
        self.noise_stddev = tank_model.geometry.sensor_noise_std_cm
        self.inflow_override: Optional[float] = None
        self.speed_multiplier = speed_multiplier
        self.elapsed_sec = 0.0
        self.started_at = time.monotonic()
        self._buffer: deque[dict] = deque(maxlen=OFFLINE_BUFFER_SIZE)
        self.evaluator = EdgeWarningEvaluator(
            warn_threshold_pct=config.WATER_LEVEL_WARN_PCT,
            crit_threshold_pct=config.WATER_LEVEL_CRIT_PCT,
            hysteresis_pct=config.WATER_LEVEL_HYSTERESIS_PCT,
        )

    def get_inflow(self, elapsed_sec: float) -> float:
        """Pump rate: fixed when overridden, otherwise a slow swing around the design rate."""
        if self.inflow_override is not None:
            return max(0.0, self.inflow_override)
        base_q = self.tank.default_q_in
        freq = 0.03 if self.node_id == "node_01" else 0.02
        return max(2.0, base_q + 0.4 * base_q * math.sin(freq * elapsed_sec))

    def step(self, dt_sec: float, now: Optional[datetime] = None) -> Optional[dict]:
        """Advance physics by dt and return a telemetry payload, or None if the node is silent."""
        if self.is_paused:
            return None
        q_in = self.get_inflow(self.elapsed_sec)
        self.elapsed_sec += dt_sec
        self.tank.step_rk4(dt_sec=dt_sec * self.speed_multiplier, q_in=q_in)
        if self.is_disconnected:
            return None

        geo = self.tank.geometry
        self.sequence += 1
        distance = level = pct = None
        if self.sensor_fault:
            status, flags = "invalid", ["sensor_echo_timeout", "fault_injected"]
        else:
            status, flags = "valid", []
            noisy = self.tank.current_level_cm + self.rng.gauss(0, self.noise_stddev)
            level = round(max(0.0, min(geo.max_height_cm, noisy)), 2)
            distance = round(geo.distance_from_level(level), 2)
            pct = round(100.0 * level / geo.max_height_cm, 2)

        alert_state, led_mode = self.evaluator.evaluate(water_pct=pct, is_valid=(status == "valid"))
        rain_raw = int(2048 + 1024 * math.sin(0.01 * self.elapsed_sec))
        return {
            "schema_version": "1.0",
            "device_id": self.node_id,
            "zone_id": self.zone_id,
            "sequence": self.sequence,
            "timestamp": (now or datetime.now(timezone.utc)).isoformat(),
            "distance_cm": distance,
            "water_level_cm": level,
            "water_level_pct": pct,
            "rain_sensor_raw": rain_raw,
            "rain_indicator_pct": round(rain_raw / 4095.0 * 100.0, 2),
            "sensor_status": status,
            "source": "PYTHON_SIMULATED",
            "quality_flags": flags,
            "alert_state": alert_state.value,
            "led_indicator": led_mode.value,
            "inflow_cm3_s": round(q_in, 2),
        }

    def outbox(self, reading: Optional[dict]) -> list[dict]:
        """Readings to transmit now: buffers during a link outage, then drains oldest first."""
        if reading is not None:
            self._buffer.append(reading)
        if self.network_down or self.is_disconnected:
            return []
        ready = list(self._buffer)
        self._buffer.clear()
        return ready

    def apply_control(self, params: dict) -> None:
        """Apply operator settings; keys that are absent keep their current value."""
        if "paused" in params:
            self.is_paused = bool(params["paused"])
        if "disconnected" in params:
            self.is_disconnected = bool(params["disconnected"])
        if "network_down" in params:
            self.network_down = bool(params["network_down"])
        if "sensor_fault" in params:
            self.sensor_fault = bool(params["sensor_fault"])
        if "inflow_override" in params:
            value = params["inflow_override"]
            self.inflow_override = None if value is None else float(value)
        if "drainage_k_override" in params:
            self.tank.drainage_k = max(0.0, float(params["drainage_k_override"]))
        if "reset_level" in params:
            level = float(params["reset_level"])
            self.tank.current_level_cm = min(max(level, 0.0), self.tank.geometry.max_height_cm)

    def get_status_payload(self) -> dict:
        return {
            "device_id": self.node_id,
            "node_id": self.node_id,
            "wifi": not self.is_disconnected,
            "mqtt": True,
            "uptime_sec": int(time.monotonic() - self.started_at),
            "sequence": self.sequence,
            "alert_state": self.evaluator.current_state.value,
            "heap_free": 0,
            "source": "PYTHON_SIMULATED",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


def create_nodes(seed: int, initial_sequence: Callable[[str], int] = lambda _node: 0) -> dict[str, SimulatedNode]:
    """One simulated node per tank in tanks.json."""
    nodes = {}
    for model in create_default_tanks().values():
        geo = model.geometry
        nodes[geo.node_id] = SimulatedNode(
            geo.node_id, geo.zone_id, model, seed=seed, initial_sequence=initial_sequence(geo.node_id)
        )
    return nodes


class InternalNodeSimulator:
    """Feeds simulated nodes straight into the ingestion service, for running without a broker."""

    def __init__(self, callback: Callable[[dict], object], interval_sec: float, seed: int):
        self.nodes = create_nodes(seed)
        self._callback = callback
        self._interval = interval_sec
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._published = 0

    @property
    def stats(self) -> dict:
        return {"running": self._thread is not None, "messages_published": self._published}

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="node-sim", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        last = time.monotonic()
        while not self._stop.wait(self._interval):
            now = time.monotonic()
            for node in self.nodes.values():
                for reading in node.outbox(node.step(now - last)):
                    self._callback(reading)
                    self._published += 1
            last = now

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
