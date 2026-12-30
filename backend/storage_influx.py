"""
CivicTwin-R — InfluxDB 2.x Time-Series Storage Backend

Persists telemetry records to an InfluxDB 2.x instance and provides
Flux-based range and latest-value queries.
"""

from __future__ import annotations

import csv
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from backend import config
from backend.models import IngestedTelemetry
from backend.storage import StorageBackend

if TYPE_CHECKING:
    from backend.storage import SQLiteStorage

logger = logging.getLogger("civictwin.storage.influx")


def _escape_flux(value: str) -> str:
    """Escape backslashes and quotes before interpolating values into Flux string literals."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "").replace("\r", "")


COUNT_CACHE_SEC = 15.0
BATCH_ROWS = 500
IDLE_CHECK_SEC = 30.0   # how often access is confirmed while no reading arrives
MAX_RETRY_SEC = 60.0

_FLOATS = ("distance_cm", "water_level_cm", "water_level_pct", "rain_indicator_pct", "inflow_cm3_s")


class MirrorError(Exception):
    """Why InfluxDB cannot be used, as a state for the status page and a sentence for a person."""

    def __init__(self, state: str, message: str):
        super().__init__(message)
        self.state = state


def _describe(error: Exception) -> MirrorError:
    if isinstance(error, MirrorError):
        return error
    status = getattr(error, "status", None)
    if status in (401, 403):
        return MirrorError("unauthorized", "InfluxDB is running but refuses INFLUXDB_TOKEN from .env")
    if status == 404:
        return MirrorError("bucket_missing", "InfluxDB does not know the organisation or bucket set in .env")
    if status:
        return MirrorError("error", f"InfluxDB answered with HTTP {status}")
    return MirrorError("unreachable", "InfluxDB does not answer")


def _point(row: dict):
    from influxdb_client import Point

    point = Point("telemetry").time(row["event_timestamp"])
    for tag in ("zone_id", "device_id", "source", "sensor_status", "reconstruction_method", "scenario_id"):
        if row.get(tag):
            point.tag(tag, row[tag])
    point.field("sequence", int(row["sequence"]))
    point.field("is_reconstructed", int(row.get("is_reconstructed") or 0))
    if row.get("rain_sensor_raw") is not None:
        point.field("rain_sensor_raw", int(row["rain_sensor_raw"]))
    for name in _FLOATS:
        if row.get(name) is not None:
            point.field(name, float(row[name]))
    return point


class InfluxMirror:
    """
    Copies the SQLite telemetry table into InfluxDB from a background thread. The position reached is
    kept in SQLite for each bucket, so readings stored while InfluxDB was down, or before it accepted
    the token, follow once it does, and a new bucket is filled from the start. Writing a reading twice
    is harmless: it overwrites the same point.
    """

    def __init__(self, influx: InfluxDBStorage):
        self._influx = influx
        self._source: Optional[SQLiteStorage] = None
        self._thread: Optional[threading.Thread] = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._state = {"state": "stopped", "detail": None, "last_write_at": None, "refused_by_retention": 0}
        self._cursor: Optional[int] = None

    def start(self, source: SQLiteStorage) -> None:
        self._source = source
        self._set(state="starting")
        self._thread = threading.Thread(target=self._run, name="influx-mirror", daemon=True)
        self._thread.start()

    def notify(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=6)
            self._thread = None
            self._set(state="stopped")

    def progress(self) -> dict:
        with self._lock:
            out = dict(self._state)
            cursor = self._cursor
        running = self._thread is not None and self._source is not None
        out["pending"] = self._source.count_after(cursor or 0) if running else 0
        return out

    def _set(self, **changes) -> None:
        with self._lock:
            self._state.update(changes)

    def _run(self) -> None:
        retry = 1.0
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self._copy_all()
                retry = 1.0
            except MirrorError as e:
                if self.progress()["state"] != e.state:
                    logger.warning("%s; readings stay in SQLite and are copied when it recovers", e)
                self._set(state=e.state, detail=str(e))
                self._stop.wait(retry)
                retry = min(MAX_RETRY_SEC, retry * 2)
                continue
            except Exception:
                logger.exception("Copying to InfluxDB failed")
                self._set(state="error", detail="Unexpected error; see the server log")
                self._stop.wait(MAX_RETRY_SEC)
                continue
            self._wake.wait(IDLE_CHECK_SEC)

    def _copy_all(self) -> None:
        target = self._influx.check_access()
        with self._lock:
            self._cursor = cursor = self._source.mirror_cursor(target)
        while not self._stop.is_set():
            rows = self._source.rows_after(cursor, BATCH_ROWS)
            if not rows:
                self._set(state="synced", detail=None)
                return
            if len(rows) == BATCH_ROWS:
                self._set(state="catching_up", detail=None)
            refused = self._influx.write_rows(rows)
            cursor = rows[-1]["id"]
            self._source.save_mirror_cursor(target, cursor)
            with self._lock:
                self._cursor = cursor
                self._state["refused_by_retention"] += refused
                self._state["last_write_at"] = datetime.now(timezone.utc).isoformat()


class InfluxDBStorage(StorageBackend):
    """InfluxDB 2.x implementation of StorageBackend."""

    def __init__(
        self,
        url: Optional[str] = None,
        token: Optional[str] = None,
        org: Optional[str] = None,
        bucket: Optional[str] = None,
    ):
        import influxdb_client
        from influxdb_client.client.write_api import SYNCHRONOUS

        self._url = url or config.INFLUXDB_URL
        self._token = token or config.INFLUXDB_TOKEN
        self._org = org or config.INFLUXDB_ORG
        self._bucket = bucket or config.INFLUXDB_BUCKET

        self._client = influxdb_client.InfluxDBClient(
            url=self._url,
            token=self._token,
            org=self._org,
            timeout=5000,
        )
        self._write_api = self._client.write_api(write_options=SYNCHRONOUS)
        self._query_api = self._client.query_api()
        self._count_lock = threading.Lock()
        self._last_count: Optional[int] = None
        self._counted_at = 0.0
        self.mirror = InfluxMirror(self)
        logger.info("InfluxDB storage initialized for org='%s', bucket='%s'", self._org, self._bucket)

    @property
    def backend_type(self) -> str:
        return "influxdb"

    @property
    def is_fallback(self) -> bool:
        return False

    def check_access(self) -> str:
        """
        Returns the bucket's id, proving that the server answers, accepts the token and has the bucket.
        The /health endpoint needs no token, so it says "pass" to a client that may not write a thing.
        """
        try:
            found = self._client.buckets_api().find_buckets(name=self._bucket, org=self._org)
        except Exception as e:
            raise _describe(e) from e
        if not found or not found.buckets:
            raise MirrorError("bucket_missing", f"InfluxDB has no bucket named '{self._bucket}' for this token")
        return found.buckets[0].id

    def is_healthy(self) -> bool:
        try:
            self.check_access()
            return True
        except MirrorError:
            return False

    def write_rows(self, rows: list[dict]) -> int:
        """Writes telemetry rows in one request. Returns how many the bucket's retention refused."""
        try:
            self._write_api.write(bucket=self._bucket, org=self._org, record=[_point(r) for r in rows])
            return 0
        except Exception as e:
            if getattr(e, "status", None) == 422:
                # Older than the bucket keeps. The rest of the batch is stored; sending it again would
                # fail the same way for ever.
                dropped = re.search(r"dropped=(\d+)", str(getattr(e, "body", "")))
                return int(dropped.group(1)) if dropped else len(rows)
            raise _describe(e) from e

    def store(self, record: IngestedTelemetry) -> bool:
        row = record.model_dump(mode="json")
        row["event_timestamp"] = (record.timestamp or record.ingestion_timestamp).isoformat()
        try:
            return self.write_rows([row]) == 0
        except MirrorError as e:
            logger.warning("Failed to write to InfluxDB: %s", e)
            return False

    def report(self) -> dict:
        """What the status pages show: access, copy progress and the number of readings held."""
        progress = self.mirror.progress()
        if progress["state"] in ("stopped", "starting"):
            try:
                self.check_access()
                progress["state"] = "synced" if progress["state"] == "stopped" else "catching_up"
            except MirrorError as e:
                progress.update(state=e.state, detail=str(e))
        connected = progress["state"] in ("synced", "catching_up")
        with self._count_lock:
            fresh = time.monotonic() - self._counted_at < COUNT_CACHE_SEC
            if connected and not (fresh and self._last_count):
                self._last_count = self._count()
                self._counted_at = time.monotonic()
            count = self._last_count if connected else None
        return {**progress, "connected": connected, "records_count": count}

    def query_latest(self, zone_id: str, limit: int = 1) -> list[dict]:
        safe_bucket = _escape_flux(self._bucket)
        safe_zone = _escape_flux(zone_id)
        safe_limit = max(1, int(limit))
        query = f'''
        from(bucket: "{safe_bucket}")
            |> range(start: -30d)
            |> filter(fn: (r) => r["_measurement"] == "telemetry")
            |> filter(fn: (r) => r["zone_id"] == "{safe_zone}" or r["device_id"] == "{safe_zone}")
            |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
            |> group()
            |> sort(columns: ["_time"], desc: true)
            |> limit(n: {safe_limit})
        '''
        return self._run_query(query)

    def query_range(
        self,
        zone_id: str,
        start: datetime,
        end: datetime,
        limit: int = 1000,
    ) -> list[dict]:
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            raise TypeError("start and end must be datetime instances")
        safe_bucket = _escape_flux(self._bucket)
        safe_zone = _escape_flux(zone_id)
        safe_limit = max(1, int(limit))
        start_utc = start if start.tzinfo is not None else start.replace(tzinfo=timezone.utc)
        end_utc = end if end.tzinfo is not None else end.replace(tzinfo=timezone.utc)
        start_iso = start_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        end_iso = end_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        query = f'''
        from(bucket: "{safe_bucket}")
            |> range(start: {start_iso}, stop: {end_iso})
            |> filter(fn: (r) => r["_measurement"] == "telemetry")
            |> filter(fn: (r) => r["zone_id"] == "{safe_zone}" or r["device_id"] == "{safe_zone}")
            |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
            |> group()
            |> sort(columns: ["_time"], desc: false)
            |> limit(n: {safe_limit})
        '''
        return self._run_query(query)

    def query_all_latest(self, limit_per_zone: int = 1) -> dict[str, list[dict]]:
        safe_bucket = _escape_flux(self._bucket)
        safe_limit = max(1, int(limit_per_zone))
        query = f'''
        from(bucket: "{safe_bucket}")
            |> range(start: -30d)
            |> filter(fn: (r) => r["_measurement"] == "telemetry")
            |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
            |> group(columns: ["zone_id"])
            |> sort(columns: ["_time"], desc: true)
            |> limit(n: {safe_limit})
        '''
        records = self._run_query(query)
        grouped: dict[str, list[dict]] = {}
        for r in records:
            zid = r.get("zone_id", "unknown")
            grouped.setdefault(zid, []).append(r)
        return grouped

    def count(self, zone_id: Optional[str] = None) -> int:
        return self._count(zone_id) or 0

    def _count(self, zone_id: Optional[str] = None) -> Optional[int]:
        """Readings held in the last 30 days, or None when InfluxDB would not say."""
        safe_bucket = _escape_flux(self._bucket)
        safe_zone = _escape_flux(zone_id) if zone_id else ""
        filter_zone = (
            f'|> filter(fn: (r) => r["zone_id"] == "{safe_zone}" or r["device_id"] == "{safe_zone}")'
            if zone_id else ""
        )
        query = f'''
        from(bucket: "{safe_bucket}")
            |> range(start: -30d)
            |> filter(fn: (r) => r["_measurement"] == "telemetry")
            |> filter(fn: (r) => r["_field"] == "sequence")
            {filter_zone}
            |> count()
        '''
        try:
            tables = self._query_api.query(query, org=self._org)
            total = 0
            for table in tables:
                for record in table.records:
                    total += record.get_value() or 0
            return total
        except Exception as e:
            logger.warning("Failed to count InfluxDB records: %s", _describe(e))
            return None

    def export_csv(self, path: Path, zone_id: Optional[str] = None) -> int:
        if zone_id:
            records = self.query_latest(zone_id, limit=5000)
        else:
            all_latest = self.query_all_latest(limit_per_zone=5000)
            records = []
            for z_records in all_latest.values():
                records.extend(z_records)

        if not records:
            return 0

        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=records[0].keys())
            writer.writeheader()
            writer.writerows(records)
        return len(records)

    def close(self):
        self.mirror.stop()
        try:
            self._write_api.close()
            self._client.close()
            logger.info("InfluxDB client closed")
        except Exception as e:
            logger.debug("InfluxDB close ignored error: %s", e)

    def _run_query(self, flux: str) -> list[dict]:
        try:
            tables = self._query_api.query(flux, org=self._org)
            rows = []
            for table in tables:
                for record in table.records:
                    row = dict(record.values)
                    row["event_timestamp"] = row.get("_time", "").isoformat() if hasattr(row.get("_time"), "isoformat") else str(row.get("_time", ""))
                    row.pop("_start", None)
                    row.pop("_stop", None)
                    row.pop("table", None)
                    row.pop("result", None)
                    rows.append(row)
            return rows
        except Exception as e:
            logger.warning("InfluxDB query failed: %s", _describe(e))
            return []
