"""
Copying readings to InfluxDB, against a stand-in server that behaves like InfluxDB 2 where it matters:
/health needs no token, everything else does. The real server is covered by test_influxdb.py.
"""

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from backend.models import DataSource, IngestedTelemetry, SensorStatus
from backend.storage import SQLiteStorage
from backend.storage_influx import InfluxDBStorage


class FakeInflux:
    def __init__(self):
        self.token = "right"
        self.bucket_id = "b1"
        self.points = {}
        self.delay = 0.0
        self.retention_before = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body, kind="application/json"):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _allowed(self):
                if self.headers.get("Authorization") == f"Token {fake.token}":
                    return True
                self._send(401, '{"code":"unauthorized","message":"unauthorized access"}')
                return False

            def do_GET(self):
                url = urlparse(self.path)
                if url.path in ("/health", "/ping"):
                    return self._send(200, '{"name":"influxdb","status":"pass","version":"v2.7"}')
                if not self._allowed():
                    return None
                name = parse_qs(url.query).get("name", [""])[0]
                found = [{"id": fake.bucket_id, "name": name, "retentionRules": []}] if fake.bucket_id else []
                return self._send(200, json.dumps({"buckets": found}))

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                time.sleep(fake.delay)
                if not self._allowed():
                    return None
                if self.path.startswith("/api/v2/query"):
                    total = len(fake.points)
                    return self._send(200, "#datatype,string,long,long\r\n#group,false,false,false\r\n"
                                           f"#default,_result,,\r\n,result,table,_value\r\n,,0,{total}\r\n\r\n",
                                      "text/csv")
                dropped = 0
                for line in body.splitlines():
                    series, _, stamp = line.rsplit(" ", 2)
                    if fake.retention_before and int(stamp) < fake.retention_before.timestamp() * 1e9:
                        dropped += 1
                    else:
                        fake.points[(series, stamp)] = line
                if dropped:
                    return self._send(422, json.dumps({
                        "code": "unprocessable entity",
                        "message": f"partial write: points beyond retention policy dropped={dropped}"}))
                return self._send(204, "")

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def fake():
    f = FakeInflux()
    yield f
    f.server.shutdown()
    f.server.server_close()


@pytest.fixture
def pair(fake, tmp_path):
    opened = []

    def make(token="right"):
        influx = InfluxDBStorage(fake.url, token, "civictwin", "telemetry")
        store = SQLiteStorage(str(tmp_path / "t.db"), secondary_storage=influx)
        opened.append(store)
        return store, influx

    yield make
    for store in opened:
        store.close()


def reading(i, ts=None):
    ts = ts or datetime.now(timezone.utc) - timedelta(seconds=1000 - i)
    return IngestedTelemetry(device_id="node_01", zone_id="zone_01", sequence=i, timestamp=ts,
                             water_level_cm=20.0, water_level_pct=40.0, sensor_status=SensorStatus.VALID,
                             source=DataSource.PYTHON_SIMULATED)


def wait_for(condition, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_a_refused_token_is_not_reported_as_connected(fake, pair):
    """The defect: /health passed, every write was refused, and the page said connected with 0 readings."""
    store, influx = pair(token="wrong")
    assert store.store(reading(1))
    assert wait_for(lambda: influx.mirror.progress()["state"] == "unauthorized")
    report = influx.report()
    assert report["connected"] is False
    assert report["records_count"] is None, "unknown must not be shown as zero"
    assert report["pending"] == 1
    assert "INFLUXDB_TOKEN" in report["detail"]
    assert influx.is_healthy() is False


def test_readings_stored_during_an_outage_are_copied_afterwards(fake, pair):
    store, influx = pair()
    store.store(reading(0))
    assert wait_for(lambda: len(fake.points) == 1)
    fake.token = "changed"
    for i in range(1, 6):
        store.store(reading(i))
    assert wait_for(lambda: influx.mirror.progress()["state"] == "unauthorized")
    assert len(fake.points) == 1
    fake.token = "right"
    assert wait_for(lambda: len(fake.points) == 6)
    assert influx.report()["records_count"] == 6
    assert influx.mirror.progress()["pending"] == 0


def test_history_is_copied_once_and_the_position_survives_a_restart(fake, pair):
    store, influx = pair(token="wrong")
    for i in range(1200):  # more than two batches
        store.store(reading(i, datetime.now(timezone.utc) - timedelta(seconds=5000 - i)))
    store.close()
    store, influx = pair()
    assert wait_for(lambda: len(fake.points) == 1200)
    store.close()
    fake.points.clear()
    store, influx = pair()
    store.store(reading(5000))
    assert wait_for(lambda: len(fake.points) == 1)
    time.sleep(0.2)
    assert len(fake.points) == 1, "readings already copied were sent again"


def test_a_new_bucket_is_filled_from_the_start(fake, pair):
    store, _ = pair()
    for i in range(3):
        store.store(reading(i))
    assert wait_for(lambda: len(fake.points) == 3)
    store.close()
    fake.points.clear()
    fake.bucket_id = "b2"
    pair()
    assert wait_for(lambda: len(fake.points) == 3)


def test_readings_older_than_the_bucket_keeps_do_not_block_newer_ones(fake, pair):
    fake.retention_before = datetime.now(timezone.utc) - timedelta(days=30)
    store, influx = pair()
    store.store(reading(1, datetime(2023, 12, 4, tzinfo=timezone.utc)))
    store.store(reading(2))
    assert wait_for(lambda: len(fake.points) == 1 and influx.mirror.progress()["pending"] == 0)
    assert influx.mirror.progress()["refused_by_retention"] == 1


def test_a_missing_bucket_is_named(fake, pair):
    fake.bucket_id = None
    _, influx = pair()
    assert wait_for(lambda: influx.mirror.progress()["state"] == "bucket_missing")


def test_a_slow_influxdb_does_not_hold_up_ingestion(fake, pair):
    fake.delay = 1.5
    store, _ = pair()
    began = time.monotonic()
    for i in range(20):
        assert store.store(reading(i))
    assert time.monotonic() - began < 1.0
