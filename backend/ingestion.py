"""
CivicTwin-R — MQTT Ingestion Service

Subscribes to telemetry topics, validates schemas, detects duplicates and stale
readings, evaluates threshold hysteresis, and persists to the active storage backend.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import datetime, timezone, timedelta
from typing import Optional, Callable

from backend.operating_mode import NOT_IN_USE, OperatingModes, feed_kind
from backend.models import (
    TelemetryMessage, IngestedTelemetry, SensorStatus,
    DataSource, Alert, AlertLevel, FreshnessState,
    NodeFreshnessReport, NodeStatusPayload, NodeAlertPayload,
)
from backend import config

logger = logging.getLogger("civictwin.ingestion")

STALE_TIMEOUT = timedelta(seconds=config.STALE_READING_TIMEOUT_SEC)

USABLE_STATUSES = (SensorStatus.VALID, SensorStatus.SIMULATED)
# Records from these sources describe the present state of a tank; anything else is stored for
# analysis but must not move live status, alerts or the live twin.
LIVE_SOURCES = (DataSource.OBSERVED, DataSource.WOKWI_SIMULATED, DataSource.PYTHON_SIMULATED)

# A node that has not reached NTP yet stamps readings near the Unix epoch.
EARLIEST_PLAUSIBLE_CLOCK = datetime(2020, 1, 1, tzinfo=timezone.utc)
MAX_CLOCK_LEAD = timedelta(minutes=2)

LEVEL_TOLERANCE_CM = 2.0       # noise and mounting error allowed beyond the physical tank
MAX_LEVEL_RATE_CM_S = 2.0      # about 600 cm^3/s into the smaller tank, far above the bench pump
MIN_RATE_ANOMALY_CM = 4.0
MAX_INFLOW_CM3_S = 1000.0      # 60 L/min; a bench pump delivers well under a tenth of this
MAX_PCT_MISMATCH = 5.0         # percentage points between a node's own percentage and its level

MAX_PAYLOAD_BYTES = 16 * 1024  # a reading is under 1 KB
MAX_LOGGED_CHARS = 2000


class IngestionService:
    """Validates, deduplicates, and processes incoming MQTT telemetry messages."""

    def __init__(self, storage, tank_geometries: Optional[dict] = None, modes: Optional[OperatingModes] = None):
        """
        tank_geometries maps node_id to TankGeometry and enables physical plausibility checks.
        modes decides whether a live reading is from the feed its tank follows.
        """
        self._storage = storage
        self._modes = modes
        if modes is not None:
            modes.on_change(self._forget_node)
        self._geometries = tank_geometries or {}
        self._zone_of_node = {node: g.zone_id for node, g in self._geometries.items()}
        self._node_of_zone = {zone: node for node, zone in self._zone_of_node.items()}
        self._last_sequence: dict[tuple, int] = {}
        self._recent_keys: dict[tuple, deque] = {}
        self._last_levels: dict[str, tuple[datetime, float]] = {}
        self._last_timestamps: dict[tuple, datetime] = {}
        self._last_valid_timestamps: dict[str, datetime] = {}
        self._zone_status: dict[str, dict] = {}
        self._node_status: dict[str, dict] = {}
        self._node_diagnostics: dict[str, dict] = {}
        self._zone_alert_states: dict[str, AlertLevel] = {}
        self._alerts: list[Alert] = []
        self._recent_mqtt_messages: deque[dict] = deque(maxlen=100)
        self._recent_edge_alerts: deque[tuple] = deque(maxlen=50)
        self._stats = {
            "messages_received": 0,
            "messages_valid": 0,
            "messages_invalid": 0,
            "messages_misattributed": 0,
            "messages_duplicate": 0,
            "messages_stale": 0,
            "messages_anomalous": 0,
            "messages_not_in_use": 0,
            "sequence_resets": 0,
            "messages_stored": 0,
            "status_messages_received": 0,
            "edge_alerts_received": 0,
        }
        self._callbacks: list[Callable] = []
        self._lock = threading.RLock()
        logger.info("IngestionService initialized")

    @property
    def stats(self) -> dict:
        with self._lock:
            return dict(self._stats)

    @property
    def alerts(self) -> list[Alert]:
        with self._lock:
            return list(self._alerts)

    @property
    def zone_status(self) -> dict:
        with self._lock:
            return dict(self._zone_status)

    @property
    def node_status(self) -> dict:
        with self._lock:
            return dict(self._node_status)

    @property
    def node_diagnostics(self) -> dict:
        with self._lock:
            return dict(self._node_diagnostics)

    def add_callback(self, cb: Callable):
        self._callbacks.append(cb)

    def _parse(self, topic: str, payload: bytes, kind: str) -> Optional[dict]:
        """Logs a raw message and decodes it. Returns None for anything that is not a JSON object."""
        with self._lock:
            self._recent_mqtt_messages.append({
                "topic": topic,
                "payload": payload[:MAX_LOGGED_CHARS].decode("utf-8", errors="replace"),
                "size_bytes": len(payload),
                "type": kind,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        if len(payload) > MAX_PAYLOAD_BYTES:
            logger.warning("Dropped %d byte payload on %s", len(payload), topic)
            return None
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError) as e:  # deep nesting overflows the parser's stack
            logger.warning("Malformed JSON payload on %s: %s", topic, e)
            return None
        return data if isinstance(data, dict) else None

    def _is_misattributed(self, topic: str, data: dict) -> bool:
        """
        The broker's access list limits which topics a node may write to, so the topic is the part of a
        message that can be trusted. A payload naming another node or zone is refused.
        """
        prefix = f"{config.MQTT_TOPIC_PREFIX}/"
        parts = topic[len(prefix):].split("/") if topic.startswith(prefix) else []
        if len(parts) != 3 or parts[0] not in ("nodes", "zones"):
            return False
        hierarchy, name, _ = parts
        device, zone = data.get("device_id"), data.get("zone_id")
        if hierarchy == "zones":
            zone = name if zone is None else zone
        wrong = (
            (device if hierarchy == "nodes" else zone) != name
            or (zone is not None and self._zone_of_node.get(str(device), zone) != zone)
            or (zone is not None and self._node_of_zone.get(str(zone), device) != device)
        )
        if wrong:
            logger.warning("Refused message on %s claiming to be %r in %r", topic, device, zone)
            with self._lock:
                self._stats["messages_misattributed"] += 1
        return wrong

    def process_raw(self, topic: str, payload: bytes) -> Optional[IngestedTelemetry]:
        with self._lock:
            self._stats["messages_received"] += 1
        data = self._parse(topic, payload, "telemetry")
        if data is None or self._is_misattributed(topic, data):
            with self._lock:
                self._stats["messages_invalid"] += 1
            return None

        return self.process_message(data)

    def process_message(self, data: dict) -> Optional[IngestedTelemetry]:
        ingestion_ts = datetime.now(timezone.utc)

        try:
            msg = TelemetryMessage(**data)
        except Exception as e:
            logger.warning("Schema validation failed: %s", e)
            with self._lock:
                self._stats["messages_invalid"] += 1
            return None

        is_live = msg.source in LIVE_SOURCES
        with self._lock:
            order_flag = self._register_sequence(msg)
        if order_flag == "duplicate":
            return None

        quality_flags = list(msg.quality_flags)
        if order_flag:
            quality_flags.append(order_flag)

        if is_live and msg.timestamp < EARLIEST_PLAUSIBLE_CLOCK:
            quality_flags.append("clock_unsynced")
            msg.timestamp = ingestion_ts
        elif is_live and msg.timestamp - ingestion_ts > MAX_CLOCK_LEAD:
            quality_flags.append("clock_ahead")
            msg.timestamp = ingestion_ts

        # Decided before anything below can touch the tank's status, alarms or plausibility history.
        usable = msg.sensor_status in USABLE_STATUSES and msg.water_level_cm is not None
        if is_live and self._modes is not None and not self._modes.accept(msg.device_id, msg.source, usable):
            is_live = False
            quality_flags.append(NOT_IN_USE)
            with self._lock:
                self._stats["messages_not_in_use"] += 1

        is_stale = is_live and (ingestion_ts - msg.timestamp) > STALE_TIMEOUT
        with self._lock:
            if is_stale:
                self._stats["messages_stale"] += 1
                quality_flags.append("stale")
            anomalies = self._find_anomalies(msg, data, is_live)
            if anomalies:
                self._stats["messages_anomalous"] += 1
                quality_flags.extend(anomalies)
            if "out_of_range" in anomalies:
                msg.sensor_status = SensorStatus.INVALID
        quality_flags.extend(self._reconcile(msg))
        if msg.sensor_status == SensorStatus.INVALID:
            quality_flags.append("invalid_reading")

        msg_data = msg.model_dump()
        msg_data.pop("quality_flags", None)
        record = IngestedTelemetry(
            **msg_data,
            ingestion_timestamp=ingestion_ts,
            is_duplicate=False,
            is_stale=is_stale,
            quality_flags=quality_flags,
        )

        stored = self._storage.store(record)
        with self._lock:
            self._stats["messages_valid"] += 1
            if stored:
                self._stats["messages_stored"] += 1
            is_current = is_live and self._is_newest(record)

        if is_current:
            # One implausible jump is not enough to raise an alarm; a second reading confirming the
            # new level passes the rate check and does.
            if "rate_anomaly" not in quality_flags:
                self._check_thresholds(record)
            self._update_zone_status(record)

        for cb in self._callbacks:
            try:
                cb(record)
            except Exception:
                logger.exception("Ingestion callback error")

        return record

    def _forget_node(self, tank_id: str, _mode: str) -> None:
        """The next readings come from a different node, so nothing remembered about the last one applies."""
        node = next((n for n, g in self._geometries.items() if g.tank_id == tank_id), None)
        zone = self._zone_of_node.get(node)
        with self._lock:
            for table in (self._last_levels, self._last_valid_timestamps, self._node_status,
                          self._zone_status, self._node_diagnostics, self._zone_alert_states):
                table.pop(node, None)
                table.pop(zone, None)

    def _is_other_feed(self, device_id: str, source) -> bool:
        """True for a heartbeat or alarm that says it comes from the feed its tank does not follow."""
        return source is not None and self._modes is not None and not self._modes.accept(device_id, source, False)

    def _register_sequence(self, msg: TelemetryMessage) -> Optional[str]:
        """
        Classifies a message against what this device already sent. Every reading arrives on both the
        node and the zone topic, so exact repeats are routine. A lower sequence with a newer timestamp
        is a node that rebooted; a lower sequence with an older one is a late, buffered delivery.
        """
        sender = (msg.device_id, feed_kind(msg.source))  # two nodes under one name each count from their own zero
        key = (msg.sequence, msg.timestamp)
        recent = self._recent_keys.setdefault(sender, deque(maxlen=2000))
        if key in recent:
            self._stats["messages_duplicate"] += 1
            return "duplicate"
        recent.append(key)
        last_seq = self._last_sequence.get(sender)
        last_ts = self._last_timestamps.get(sender)
        if last_seq is not None and msg.sequence <= last_seq:
            if last_ts is not None and msg.timestamp <= last_ts and msg.timestamp >= EARLIEST_PLAUSIBLE_CLOCK:
                return "late_arrival"
            self._last_sequence[sender] = msg.sequence
            self._last_timestamps[sender] = msg.timestamp
            self._stats["sequence_resets"] += 1
            logger.info("%s restarted its sequence (%d after %d)", msg.device_id, msg.sequence, last_seq)
            return "sequence_reset"
        self._last_sequence[sender] = msg.sequence
        self._last_timestamps[sender] = msg.timestamp
        return None

    def _find_anomalies(self, msg: TelemetryMessage, raw: dict, is_live: bool) -> list[str]:
        if msg.sensor_status not in USABLE_STATUSES:
            return []
        level = msg.water_level_cm
        geometry = self._geometries.get(msg.device_id)
        raw_pct = raw.get("water_level_pct")  # the model clamps, which would hide the violation
        if isinstance(raw_pct, (int, float)) and not -5.0 <= raw_pct <= 105.0:
            return ["out_of_range"]
        if level is not None:
            if level < -LEVEL_TOLERANCE_CM:
                return ["out_of_range"]
            if geometry is not None and level > geometry.max_height_cm + LEVEL_TOLERANCE_CM:
                return ["out_of_range"]
        if level is None or geometry is None or not is_live:
            return []
        flags = []
        previous = self._last_levels.get(msg.device_id)
        if previous is None or msg.timestamp > previous[0]:
            if previous is not None:
                dt = max(1.0, (msg.timestamp - previous[0]).total_seconds())
                if abs(level - previous[1]) > max(MIN_RATE_ANOMALY_CM, MAX_LEVEL_RATE_CM_S * dt):
                    flags.append("rate_anomaly")
            self._last_levels[msg.device_id] = (msg.timestamp, level)
        return flags

    def _reconcile(self, msg: TelemetryMessage) -> list[str]:
        """
        Alarms read the percentage and the twin reads the level, so both must describe the same water.
        For a known tank the level is authoritative and fills in or replaces the percentage.
        """
        flags = []
        if msg.inflow_cm3_s is not None and not 0.0 <= msg.inflow_cm3_s <= MAX_INFLOW_CM3_S:
            msg.inflow_cm3_s = None
            flags.append("inflow_out_of_range")
        geometry = self._geometries.get(msg.device_id)
        if geometry is None or msg.sensor_status not in USABLE_STATUSES:
            return flags
        height = geometry.max_height_cm
        if msg.water_level_cm is None:
            if msg.water_level_pct is not None:
                msg.water_level_cm = round(msg.water_level_pct / 100.0 * height, 3)
            return flags
        pct = min(max(msg.water_level_cm / height * 100.0, 0.0), 100.0)
        if msg.water_level_pct is None:
            msg.water_level_pct = round(pct, 2)
        elif abs(msg.water_level_pct - pct) > MAX_PCT_MISMATCH:
            msg.water_level_pct = round(pct, 2)
            flags.append("pct_mismatch")
        return flags

    def _is_newest(self, record: IngestedTelemetry) -> bool:
        current = self._node_status.get(record.device_id)
        return current is None or record.timestamp >= datetime.fromisoformat(current["last_update"])

    def _update_zone_status(self, record: IngestedTelemetry):
        with self._lock:
            alert_level = self._zone_alert_states.get(record.zone_id, AlertLevel.NORMAL)
            is_valid = record.sensor_status in USABLE_STATUSES and record.water_level_pct is not None
            record_ts = record.timestamp or record.ingestion_timestamp
            if is_valid:
                self._last_valid_timestamps[record.device_id] = record_ts
                self._last_valid_timestamps[record.zone_id] = record_ts

            last_valid_ts = self._last_valid_timestamps.get(record.device_id) or self._last_valid_timestamps.get(record.zone_id)
            last_valid_str = last_valid_ts.isoformat() if last_valid_ts else None

            status_entry = {
                "zone_id": record.zone_id,
                "device_id": record.device_id,
                "sensor_status": record.sensor_status.value,
                "water_level_pct": record.water_level_pct,
                "water_level_cm": record.water_level_cm,
                "current_level_pct": record.water_level_pct,
                "current_level_cm": record.water_level_cm,
                "rain_sensor_raw": record.rain_sensor_raw,
                "rain_indicator_pct": record.rain_indicator_pct,
                "rainfall_measurement_type": (
                    "SIMULATED_UNCALIBRATED_INDICATOR"
                    if record.rain_indicator_pct is not None
                    else None
                ),
                "alert_level": alert_level.value,
                "source": record.source.value,
                "last_update": record_ts.isoformat(),
                "last_valid_timestamp": last_valid_str,
                "is_stale": record.is_stale,
                "quality_flags": record.quality_flags,
            }
            self._zone_status[record.zone_id] = status_entry
            self._node_status[record.device_id] = status_entry

    def _check_thresholds(self, record: IngestedTelemetry):
        if record.water_level_pct is None:
            return
        if record.sensor_status in (SensorStatus.INVALID, SensorStatus.OFFLINE):
            return

        pct = record.water_level_pct
        zone_id = record.zone_id
        warn_th = config.WATER_LEVEL_WARN_PCT
        crit_th = config.WATER_LEVEL_CRIT_PCT
        hyst = config.WATER_LEVEL_HYSTERESIS_PCT

        with self._lock:
            current_state = self._zone_alert_states.get(zone_id, AlertLevel.NORMAL)
            new_state = current_state

            if current_state == AlertLevel.NORMAL:
                if pct >= crit_th:
                    new_state = AlertLevel.CRITICAL
                elif pct >= warn_th:
                    new_state = AlertLevel.WARNING
            elif current_state == AlertLevel.WARNING:
                if pct >= crit_th:
                    new_state = AlertLevel.CRITICAL
                elif pct < (warn_th - hyst):
                    new_state = AlertLevel.NORMAL
            elif current_state == AlertLevel.CRITICAL:
                if pct < (crit_th - hyst):
                    if pct >= warn_th:
                        new_state = AlertLevel.WARNING
                    else:
                        new_state = AlertLevel.NORMAL

            self._zone_alert_states[zone_id] = new_state

            if new_state != current_state:
                alert = Alert(
                    alert_id=f"alert_{zone_id}_{record.sequence}_{int(record.timestamp.timestamp())}",
                    zone_id=zone_id,
                    device_id=record.device_id,
                    alert_level=new_state,
                    water_level_pct=round(pct, 2),
                    threshold_pct=(
                        crit_th if new_state == AlertLevel.CRITICAL
                        else warn_th if new_state == AlertLevel.WARNING
                        else 0.0
                    ),
                    message=(
                        f"Zone {zone_id}: water level at {pct:.1f}% ({new_state.value})"
                        if new_state != AlertLevel.NORMAL
                        else f"Zone {zone_id}: water level normal ({pct:.1f}%)"
                    ),
                )
                self._alerts.append(alert)
                if len(self._alerts) > 100:
                    self._alerts = self._alerts[-100:]
                logger.warning("ALERT transition [%s]: %s -> %s (level=%.1f%%)",
                               zone_id, current_state.value, new_state.value, pct)

    def process_status(self, topic: str, payload: bytes) -> Optional[dict]:
        """Processes node health heartbeat payloads from ESP32 or simulated nodes."""
        with self._lock:
            self._stats["status_messages_received"] += 1
        data = self._parse(topic, payload, "status")
        if data is None or self._is_misattributed(topic, data):
            return None
        try:
            msg = NodeStatusPayload(**data)
        except Exception as e:
            logger.warning("Invalid node status payload on %s: %s", topic, e)
            return None

        dev_id = msg.device_id
        if self._is_other_feed(dev_id, msg.source):
            return None
        with self._lock:
            self._node_diagnostics[dev_id] = {
                "device_id": dev_id,
                "wifi": msg.wifi,
                "mqtt": msg.mqtt,
                "uptime_sec": msg.uptime_sec,
                "sequence": msg.sequence,
                "alert_state": msg.alert_state,
                "heap_free": msg.heap_free,
                "last_heartbeat": msg.timestamp.isoformat(),
            }
        logger.debug("Received node status for %s (uptime=%ds, heap=%d)", dev_id, msg.uptime_sec, msg.heap_free)
        return self._node_diagnostics[dev_id]

    def process_alert(self, topic: str, payload: bytes) -> Optional[dict]:
        """Processes edge-warning alert events published directly by nodes."""
        with self._lock:
            self._stats["edge_alerts_received"] += 1
        data = self._parse(topic, payload, "alert")
        if data is None or self._is_misattributed(topic, data):
            return None
        try:
            msg = NodeAlertPayload(**data)
        except Exception as e:
            logger.warning("Invalid edge alert payload on %s: %s", topic, e)
            return None

        if self._is_other_feed(msg.device_id, msg.source):
            return None

        # Nodes publish on both topic hierarchies; one event must not be listed twice.
        event_key = (msg.device_id, msg.alert_level, data.get("timestamp"), data.get("sequence"))
        with self._lock:
            if any(v is not None for v in event_key[2:]) and event_key in self._recent_edge_alerts:
                return None
            self._recent_edge_alerts.append(event_key)

        alert = Alert(
            alert_id=f"edge_{msg.device_id}_{int(datetime.now(timezone.utc).timestamp())}",
            zone_id=msg.zone_id or msg.node_id or msg.device_id,
            device_id=msg.device_id,
            alert_level=msg.alert_level,
            water_level_pct=msg.water_pct,
            threshold_pct=msg.threshold,
            timestamp=msg.timestamp,
            message=f"Edge alert from {msg.device_id}: {msg.alert_level.value} at {msg.water_pct:.1f}%",
        )
        with self._lock:
            self._alerts.append(alert)
            if len(self._alerts) > 100:
                self._alerts = self._alerts[-100:]
        logger.warning("EDGE ALERT received from %s: level=%s, pct=%.1f%%", msg.device_id, msg.alert_level.value, msg.water_pct)
        return alert.model_dump(mode="json")

    def get_all_node_freshness(self, as_of: Optional[datetime] = None) -> list[NodeFreshnessReport]:
        """Evaluates real-time data freshness across all monitored nodes (guaranteeing node_01 and node_02)."""
        now = as_of or datetime.now(timezone.utc)
        reports = []
        with self._lock:
            tracked_entities = dict(self._node_status)
            for default_node in ("node_01", "node_02"):
                if default_node not in tracked_entities:
                    tracked_entities[default_node] = {
                        "device_id": default_node,
                        "zone_id": "zone_01" if default_node == "node_01" else "zone_02",
                        "sensor_status": "offline",
                    }
            for zid, zdata in self._zone_status.items():
                dev_id = zdata.get("device_id")
                if zid not in tracked_entities and (not dev_id or dev_id not in tracked_entities):
                    tracked_entities[zid] = zdata

            for entity_id, status in tracked_entities.items():
                last_valid_str = status.get("last_valid_timestamp")
                last_attempt_str = status.get("last_update")
                last_valid_ts = datetime.fromisoformat(last_valid_str) if last_valid_str else None

                if last_valid_ts:
                    age_sec = max(0.0, (now - last_valid_ts).total_seconds())
                else:
                    age_sec = 999999.0

                sensor_st_str = status.get("sensor_status", "valid")
                try:
                    sensor_st = SensorStatus(sensor_st_str)
                except ValueError:
                    sensor_st = SensorStatus.VALID

                silent_sec = (now - datetime.fromisoformat(last_attempt_str)).total_seconds() if last_attempt_str else 0.0
                # "Invalid" describes a node that is still talking; one that has gone silent is offline.
                if sensor_st == SensorStatus.INVALID and silent_sec <= config.OFFLINE_TIMEOUT_SEC:
                    freshness = FreshnessState.INVALID
                    conn = "error"
                elif self._announced_offline(status.get("device_id", entity_id), last_attempt_str):
                    freshness = FreshnessState.OFFLINE
                    conn = "disconnected"
                elif age_sec > config.OFFLINE_TIMEOUT_SEC or sensor_st == SensorStatus.OFFLINE or last_valid_ts is None:
                    freshness = FreshnessState.OFFLINE
                    conn = "disconnected"
                elif age_sec > config.FRESHNESS_TIMEOUT_SEC:
                    freshness = FreshnessState.STALE
                    conn = "stale"
                else:
                    freshness = FreshnessState.FRESH
                    conn = "online"

                src_str = status.get("source")
                src_enum = DataSource(src_str) if src_str else None

                al_str = status.get("alert_level", "normal")
                try:
                    al_enum = AlertLevel(al_str)
                except ValueError:
                    al_enum = AlertLevel.NORMAL

                reports.append(NodeFreshnessReport(
                    node_id=status.get("device_id", entity_id),
                    zone_id=status.get("zone_id", entity_id),
                    freshness_state=freshness,
                    age_seconds=round(age_sec, 1) if last_valid_ts else None,
                    last_valid_timestamp=last_valid_str,
                    last_attempt_timestamp=last_attempt_str,
                    water_level_cm=status.get("water_level_cm"),
                    water_level_pct=status.get("water_level_pct"),
                    alert_level=al_enum,
                    sensor_status=sensor_st,
                    source=src_enum,
                    connection_state=conn,
                ))
        return reports

    def _announced_offline(self, device_id: str, last_update: Optional[str]) -> bool:
        """True if the broker delivered the node's last will after its latest reading."""
        diag = self._node_diagnostics.get(device_id)
        if not diag or diag["mqtt"]:
            return False
        return last_update is None or (
            datetime.fromisoformat(diag["last_heartbeat"]) >= datetime.fromisoformat(last_update)
        )

    def get_node_freshness(self, node_id: str, as_of: Optional[datetime] = None, now: Optional[datetime] = None) -> NodeFreshnessReport:
        """Returns the real-time freshness state for a specific node."""
        effective_now = as_of or now or datetime.now(timezone.utc)
        all_reports = self.get_all_node_freshness(as_of=effective_now)
        for r in all_reports:
            if r.node_id == node_id or r.zone_id == node_id:
                return r
        # Default report if node has never communicated
        return NodeFreshnessReport(
            node_id=node_id,
            zone_id="zone_01" if node_id == "node_01" else "zone_02",
            freshness_state=FreshnessState.OFFLINE,
            sensor_status=SensorStatus.OFFLINE,
            connection_state="disconnected",
        )

    def get_all_node_diagnostics(self) -> dict:
        """Returns dictionary of all active node diagnostics."""
        with self._lock:
            return dict(self._node_diagnostics)

    def get_recent_mqtt_messages(self, limit: int = 50) -> list[dict]:
        """Returns most recently received MQTT messages across all topics."""
        with self._lock:
            return list(reversed(self._recent_mqtt_messages))[:limit]

    def get_health(self) -> dict:
        return {
            "status": "running",
            "stats": self.stats,
            "zones_tracked": len(self._zone_status),
            "nodes_tracked": len(self._node_status),
            "diagnostics_tracked": len(self._node_diagnostics),
            "active_alerts": sum(1 for s in self._zone_alert_states.values() if s != AlertLevel.NORMAL),
        }


class MQTTIngestionClient:
    """MQTT client subscribing to telemetry, status, and alert topics."""

    def __init__(self, ingestion: IngestionService):
        self._ingestion = ingestion
        self._client = None
        self._connected = False
        self._topic_prefix = config.MQTT_TOPIC_PREFIX

    def start(self) -> bool:
        try:
            import paho.mqtt.client as mqtt

            import os
            import uuid

            unique_client_id = f"{config.MQTT_CLIENT_ID}_ingestion_{os.getpid()}_{uuid.uuid4().hex[:6]}"
            self._client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=unique_client_id,
            )

            if config.MQTT_USERNAME:
                self._client.username_pw_set(config.MQTT_USERNAME, config.MQTT_PASSWORD)

            self._client.on_connect = self._on_connect
            self._client.on_disconnect = self._on_disconnect
            self._client.on_message = self._on_message

            self._client.connect_async(config.MQTT_BROKER_HOST, config.MQTT_BROKER_PORT)
            self._client.loop_start()
            logger.info("MQTT client connecting to %s:%d", config.MQTT_BROKER_HOST, config.MQTT_BROKER_PORT)
            return True
        except Exception as e:
            logger.warning("MQTT client start failed: %s", e)
            return False

    def stop(self):
        if self._client:
            self._client.loop_stop()
            self._client.disconnect()
            self._connected = False
            logger.info("MQTT client stopped")

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            self._connected = True
            topics = [
                f"{self._topic_prefix}/zones/+/telemetry",
                f"{self._topic_prefix}/zones/+/status",
                f"{self._topic_prefix}/zones/+/alerts",
                f"{self._topic_prefix}/nodes/+/telemetry",
                f"{self._topic_prefix}/nodes/+/status",
                f"{self._topic_prefix}/nodes/+/alerts",
            ]
            for t in topics:
                client.subscribe(t, qos=config.MQTT_QOS)
            logger.info("MQTT connected, subscribed to %d topic filters", len(topics))
        else:
            logger.error("MQTT connection failed with code %s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self._connected = False
        logger.warning("MQTT disconnected (rc=%s)", reason_code)

    def _on_message(self, client, userdata, msg):
        topic = msg.topic
        # An exception here would end paho's network thread and stop all ingestion without a sign.
        try:
            if topic.endswith("/status"):
                self._ingestion.process_status(topic, msg.payload)
            elif topic.endswith("/alerts"):
                self._ingestion.process_alert(topic, msg.payload)
            else:
                self._ingestion.process_raw(topic, msg.payload)
        except Exception:
            logger.exception("Failed to process message on %s", topic)

