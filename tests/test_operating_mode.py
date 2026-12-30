"""One tank, one feed: simulated and physical readings must never be mixed into one twin."""

from datetime import datetime, timedelta, timezone

import pytest

from backend.ingestion import IngestionService
from backend.operating_mode import NOT_IN_USE
from backend.storage import SQLiteStorage
from backend.twin_service import TwinService
from backend.twin_store import TwinStore
from digital_twin.tank_twin import create_default_tanks


class Rig:
    def __init__(self, path):
        self.path = str(path)
        self.t = datetime.now(timezone.utc) - timedelta(minutes=5)
        self.seq = 0
        self.open()

    def open(self):
        tanks = create_default_tanks()
        self.storage = SQLiteStorage(self.path)
        self.twin = TwinService(tanks, self.storage, TwinStore(self.path))
        self.twin.start()
        self.ingestion = IngestionService(
            self.storage, {t.geometry.node_id: t.geometry for t in tanks.values()}, self.twin.modes)
        self.ingestion.add_callback(self.twin.on_record)

    def close(self):
        self.twin.close()
        self.storage.close()

    def send(self, level, source, **kw):
        self.seq += 1
        self.t += timedelta(seconds=5)
        return self.ingestion.process_message({
            "device_id": "node_01", "zone_id": "zone_01", "sequence": self.seq,
            "timestamp": self.t.isoformat(), "water_level_cm": level, "sensor_status": "valid",
            "inflow_cm3_s": 25.0, "source": source, **kw})

    @property
    def state(self):
        return next(s for s in self.twin.states(self.t) if s["tank_id"] == "tank_01")


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path / "m.db")
    yield r
    r.close()


def test_the_first_reading_decides(rig):
    assert rig.state["operating_mode"]["mode"] is None
    rig.send(20, "PYTHON_SIMULATED")
    assert rig.state["operating_mode"]["mode"] == "simulated"


def test_a_physical_node_takes_over_and_the_estimate_starts_again(rig):
    for _ in range(10):
        rig.send(20, "PYTHON_SIMULATED")
    record = rig.send(33, "OBSERVED")
    state = rig.state
    assert state["operating_mode"]["mode"] == "physical"
    assert state["telemetry_source"] == "OBSERVED"
    assert state["counters"]["assimilated"] <= 1, "simulated readings leaked into the physical twin"
    assert abs(state["estimated_level_cm"] - 33) < 1
    assert "rate_anomaly" not in record.quality_flags, "the jump is a change of tank, not of level"


def test_simulated_readings_are_set_aside_once_a_physical_node_reports(rig):
    for _ in range(5):
        rig.send(33, "OBSERVED")
    before = rig.state["counters"]
    record = rig.send(48, "PYTHON_SIMULATED")
    assert NOT_IN_USE in record.quality_flags
    assert rig.state["counters"] == before
    assert rig.ingestion.zone_status["zone_01"]["water_level_cm"] == 33
    assert not rig.ingestion.alerts, "a set-aside reading raised an alarm"
    assert rig.state["operating_mode"]["set_aside"] == 1
    assert rig.storage.query_latest("node_01")[0]["water_level_cm"] == 48, "it is still kept on record"


def test_a_faulty_physical_node_does_not_take_over(rig):
    rig.send(20, "PYTHON_SIMULATED")
    rig.send(None, "OBSERVED", sensor_status="invalid")
    assert rig.state["operating_mode"]["mode"] == "simulated"


def test_only_the_operator_can_return_to_the_simulated_node(rig):
    rig.send(33, "OBSERVED")
    rig.t += timedelta(minutes=2)
    rig.send(20, "PYTHON_SIMULATED")
    assert rig.state["operating_mode"]["mode"] == "physical"
    rig.twin.modes.select("tank_01", "simulated")
    rig.send(20, "PYTHON_SIMULATED")
    assert rig.state["telemetry_source"] == "PYTHON_SIMULATED"


def test_a_restart_keeps_the_mode_and_restores_only_that_feed(rig):
    for _ in range(5):
        rig.send(33, "OBSERVED")
        rig.send(48, "PYTHON_SIMULATED")
    rig.close()
    rig.open()
    state = rig.state
    assert state["operating_mode"]["mode"] == "physical"
    assert abs(state["estimated_level_cm"] - 33) < 1.5


def test_an_alarm_from_the_other_feed_is_ignored(rig):
    rig.send(33, "OBSERVED")
    alarm = b'{"device_id":"node_01","zone_id":"zone_01","alert_level":"critical","water_pct":90,"source":"%s"}'
    topic = "civictwin/v1/nodes/node_01/alerts"
    assert rig.ingestion.process_alert(topic, alarm % b"PYTHON_SIMULATED") is None
    assert rig.ingestion.process_alert(topic, alarm % b"OBSERVED") is not None


def test_replayed_history_reaches_neither_the_twin_nor_the_mode(rig):
    rig.send(20, "PYTHON_SIMULATED")
    rig.send(45, "REPLAYED_HISTORICAL")
    assert rig.state["operating_mode"]["mode"] == "simulated"
    assert abs(rig.state["estimated_level_cm"] - 20) < 1


def test_a_node_never_heard_from_claims_no_source(rig):
    report = rig.ingestion.get_node_freshness("node_02")
    assert report.source is None and report.age_seconds is None
