#!/usr/bin/env python3
"""
CivicTwin-R — Live Two-Node MQTT Cyber-Physical Telemetry Simulator

Simulates two distinct physical monitoring nodes:
  - Node 01: Tank 1 (Adyar Basin / Saidapet Prototype) — Area 299.87 cm², H_max 50 cm, k=4.5
  - Node 02: Tank 2 (Cooum Basin / Urban Retention Prototype) — Area 450.13 cm², H_max 60 cm, k=6.0

Publishes real-time telemetry, node health status, and edge alerts over native MQTT (1883).
Supports live interactive control: pause, resume, sensor dropout, surge inflow, and fault injection.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sqlite3
import sys
import threading
import time
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import paho.mqtt.client as mqtt

from backend import config
from backend.node_simulator import SimulatedNode, create_nodes

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("civictwin.mqtt_sim")

CONTROL_FILE = PROJECT_ROOT / ".run" / "simulator_control.json"


def _initial_sequence_for_node(node_id: str) -> int:
    """Return a monotonic starting sequence strictly above persisted SQLite rows."""
    base = int(time.time())
    db_path = Path(config.SQLITE_DB_PATH)
    if not db_path.exists():
        return base
    try:
        with sqlite3.connect(str(db_path), timeout=2.0) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) FROM telemetry WHERE device_id = ?",
                (node_id,),
            ).fetchone()
            max_seq = int(row[0]) if row and row[0] is not None else 0
            return max(base, max_seq)
    except sqlite3.Error as exc:
        logger.debug("Could not inspect max sequence for %s: %s", node_id, exc)
        return base


class MultiNodeMqttSimulator:
    """Manages dual simulated nodes and handles real MQTT publishing."""

    def __init__(
        self,
        broker_host: str = "localhost",
        broker_port: int = 1883,
        step_interval_sec: float = 5.0,
        seed: int = 42,
    ):
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.interval = step_interval_sec
        self.running = False
        self.client: mqtt.Client | None = None
        self.connected = False

        self.nodes = create_nodes(seed, _initial_sequence_for_node)
        # Commands left over from an earlier run do not apply to this one.
        self._control_seen = max((c["id"] for c in self._commands()), default=0)
        self._last_alert = dict.fromkeys(self.nodes, "normal")
        self._lock = threading.Lock()
        self.prefix = config.MQTT_TOPIC_PREFIX

    def connect(self) -> bool:
        try:
            self.client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"civictwin_node_sim_{os.getpid()}",
            )
            if config.MQTT_USERNAME:
                self.client.username_pw_set(config.MQTT_USERNAME, config.MQTT_PASSWORD)
            self.client.on_connect = self._on_connect
            self.client.on_disconnect = self._on_disconnect

            logger.info("Connecting simulator to MQTT broker %s:%d...", self.broker_host, self.broker_port)
            # Asynchronous, so the simulator can start before the broker and still attach to it.
            self.client.connect_async(self.broker_host, self.broker_port, keepalive=30)
            self.client.loop_start()
            return True
        except Exception as e:
            logger.error("Failed to connect to MQTT broker: %s", e)
            return False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            self.connected = True
            logger.info("Simulator connected to MQTT broker successfully.")
        else:
            logger.warning("Simulator MQTT connect returned code: %s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        logger.warning("Simulator disconnected from MQTT broker (rc=%s)", reason_code)

    @staticmethod
    def _commands() -> list[dict]:
        """Recent commands from the operator interface, oldest first."""
        try:
            return json.loads(CONTROL_FILE.read_text())["commands"]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning("Control file ignored: %s", e)
            return []

    def read_control_file(self):
        """Applies every command not seen yet, in order: several may arrive between two polls."""
        for command in self._commands():
            if command["id"] <= self._control_seen:
                continue
            self._control_seen = command["id"]
            with self._lock:
                for node_id, params in command["nodes"].items():
                    if node_id in self.nodes:
                        self.nodes[node_id].apply_control(params)

    def start(self):
        self.running = True
        self.connect()

        last_step = time.time()
        last_status = time.time()

        logger.info("CivicTwin-R Two-Node MQTT Simulator active (interval=%.1fs)", self.interval)

        while self.running:
            now = time.time()
            self.read_control_file()

            if now - last_step >= self.interval:
                dt = now - last_step
                last_step = now

                with self._lock:
                    for _node_id, node in self.nodes.items():
                        for reading in node.outbox(node.step(dt)):
                            self._publish_reading(node, reading)

            # Node health heartbeats every 30 seconds
            if now - last_status >= 30.0:
                last_status = now
                with self._lock:
                    for _node_id, node in self.nodes.items():
                        if self.connected and self.client and not node.is_disconnected:
                            status_data = node.get_status_payload()
                            st_payload = json.dumps(status_data)
                            self.client.publish(f"{self.prefix}/nodes/{node.node_id}/status", st_payload)
                            self.client.publish(f"{self.prefix}/zones/{node.zone_id}/status", st_payload)

            time.sleep(0.5)

    def _publish_reading(self, node: SimulatedNode, reading: dict) -> None:
        if not self.client:
            return
        # QoS 1 messages queue inside paho while the broker is away and go out on reconnect.
        payload = json.dumps(reading)
        self.client.publish(f"{self.prefix}/nodes/{node.node_id}/telemetry", payload, qos=1)
        self.client.publish(f"{self.prefix}/zones/{node.zone_id}/telemetry", payload, qos=1)

        state = reading["alert_state"]
        if state == self._last_alert[node.node_id]:
            return
        self._last_alert[node.node_id] = state
        if state in ("warning", "critical"):
            alert = json.dumps({
                "device_id": node.node_id,
                "node_id": node.node_id,
                "zone_id": node.zone_id,
                "alert_level": state,
                "water_pct": reading["water_level_pct"],
                "threshold": config.WATER_LEVEL_CRIT_PCT if state == "critical" else config.WATER_LEVEL_WARN_PCT,
                "timestamp": reading["timestamp"],
                "source": reading["source"],
            })
            self.client.publish(f"{self.prefix}/nodes/{node.node_id}/alerts", alert, qos=1)
            self.client.publish(f"{self.prefix}/zones/{node.zone_id}/alerts", alert, qos=1)

    def stop(self):
        logger.info("Stopping two-node simulator...")
        self.running = False
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()
        logger.info("Simulator stopped.")


def main():
    parser = argparse.ArgumentParser(description="CivicTwin-R Two-Node MQTT Simulator")
    parser.add_argument("--broker", default=config.MQTT_BROKER_HOST, help="MQTT broker host")
    parser.add_argument("--port", type=int, default=config.MQTT_BROKER_PORT, help="MQTT broker port")
    parser.add_argument("--interval", type=float, default=5.0, help="Publish interval in seconds")
    parser.add_argument("--seed", type=int, default=config.RANDOM_SEED, help="Random seed")
    args = parser.parse_args()

    # Ensure .run directory exists
    CONTROL_FILE.parent.mkdir(parents=True, exist_ok=True)

    sim = MultiNodeMqttSimulator(
        broker_host=args.broker,
        broker_port=args.port,
        step_interval_sec=args.interval,
        seed=args.seed,
    )

    def _sig_handler(sig, frame):
        sim.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    sim.start()


if __name__ == "__main__":
    main()
