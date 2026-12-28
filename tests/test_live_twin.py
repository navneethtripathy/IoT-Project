"""
Live twin, scenario engine and ingestion reliability.

Reference solutions are analytical wherever one exists. Synthetic tanks used to drive the filter are
integrated here with a fine explicit scheme, independently of the RK4 code under test.
"""

import json
import math
import random
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.request_guard import is_allowed_host
from backend.ingestion import IngestionService, MQTTIngestionClient
from backend.models import FreshnessState, SensorStatus
from backend.node_simulator import create_nodes
from backend.storage import MemoryStorage, SQLiteStorage
from backend.twin_service import TwinService
from backend.twin_store import TwinStore
from digital_twin import tank_scenarios as ts
from digital_twin.live_twin import LiveTwinManager, SyncState, TankTwin
from digital_twin.tank_twin import TankGeometry, calibrate_drain_down, create_default_tanks

T0 = datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(sec: float) -> datetime:
    return T0 + timedelta(seconds=sec)


class RealTank:
    """Ground truth: forward Euler at 10 ms, deliberately not the integrator being tested."""

    def __init__(self, tank_id="tank_01", level=15.0, leak=0.0, outlet=1.0, noise=0.3, seed=1):
        self.m = create_default_tanks()[tank_id]
        self.h, self.leak, self.outlet = level, leak, outlet
        self.rng, self.noise = random.Random(seed), noise

    def run(self, seconds: float, q: float) -> float:
        for _ in range(round(seconds / 0.01)):
            dh = (q - self.leak - self.outlet * self.m.drainage_k * math.sqrt(max(self.h, 0))) / self.m.geometry.area_cm2
            self.h = min(max(self.h + 0.01 * dh, 0.0), self.m.geometry.max_height_cm)
        return self.h

    def read(self) -> float:
        return self.h + self.rng.gauss(0, self.noise)


def drive(twin: TankTwin, real: RealTank, start: float, seconds: float, q, metered=True, dt=5.0) -> float:
    t = start
    while t < start + seconds:
        flow = q(t) if callable(q) else q
        real.run(dt, flow)
        t += dt
        twin.update(at(t), real.read(), flow if metered else None, "PYTHON_SIMULATED")
    return t


def new_twin(tank_id="tank_01") -> TankTwin:
    return TankTwin(create_default_tanks()[tank_id])


class TestStateSynchronisation:
    def test_filter_beats_the_raw_sensor(self):
        twin, real = new_twin(), RealTank()
        err_est, err_raw, t = [], [], 0.0
        for i in range(240):
            q = 25 + 10 * math.sin(0.02 * t)
            real.run(5, q)
            t += 5
            z = real.read()
            twin.update(at(t), z, q, "PYTHON_SIMULATED")
            if i > 20:
                err_est.append(abs(twin.level - real.h))
                err_raw.append(abs(z - real.h))
        assert sum(err_est) < 0.6 * sum(err_raw)
        assert twin.sync_state(at(t)) is SyncState.SYNCED

    def test_infers_unmetered_inflow(self):
        twin, real = new_twin(), RealTank()
        drive(twin, real, 0, 900, 32.0, metered=False)
        assert twin.net_inflow == pytest.approx(32.0, abs=3.0)
        assert twin.state(at(900))["inflow_basis"] == "inferred"

    def test_uncertainty_covers_the_truth_during_a_gap(self):
        misses = 0
        for seed in range(20):
            twin, real = new_twin(), RealTank(seed=seed)
            t = drive(twin, real, 0, 300, 25.0)
            real.run(300, 25.0)
            ahead = twin._look_ahead(at(t + 300))
            misses += abs(ahead.level - real.h) > 1.96 * ahead.sigma
            assert ahead.sigma > twin.sigma
        assert misses <= 3

    def test_water_balance_closes(self):
        twin, real = new_twin(), RealTank()
        t = drive(twin, real, 0, 600, lambda t: 25 + 15 * math.sin(0.01 * t))
        wb = twin.state(at(t))["water_balance"]
        assert abs(wb["closure_error_cm3"]) < 0.01
        assert wb["inflow_cm3"] > 0 and wb["outflow_cm3"] > 0

    def test_overflow_is_accounted_not_lost(self):
        twin, real = new_twin(), RealTank(level=48, noise=0.0)
        t = drive(twin, real, 0, 400, 60.0)
        wb = twin.state(at(t))["water_balance"]
        assert twin.level == pytest.approx(50.0, abs=0.1)
        # At the rim everything beyond the outlet capacity spills.
        assert wb["overflow_cm3"] > 0.5 * (60 - 4.5 * math.sqrt(50)) * 200
        assert abs(wb["closure_error_cm3"]) < 0.01

    def test_same_input_gives_same_state(self):
        runs = []
        for _ in range(2):
            twin, real = new_twin(), RealTank(seed=7)
            drive(twin, real, 0, 200, 25.0)
            runs.append(twin.state(at(200)))
        assert runs[0] == runs[1]


class TestFaultsAndRecovery:
    def test_single_spike_is_rejected(self):
        twin, real = new_twin(), RealTank()
        t = drive(twin, real, 0, 200, 25.0)
        before = twin.level
        twin.update(at(t + 5), 44.0, 25.0, "PYTHON_SIMULATED")
        assert twin.counters["rejected_outliers"] == 1
        assert abs(twin.level - before) < 0.5

    def test_confirmed_step_is_accepted(self):
        twin, real = new_twin(), RealTank()
        t = drive(twin, real, 0, 200, 25.0)
        real.h = 40.0
        drive(twin, real, t, 30, 25.0)
        assert twin.counters["level_steps"] == 1
        assert twin.level == pytest.approx(real.h, abs=0.6)

    def test_gap_is_estimated_then_bridged(self):
        twin, real = new_twin(), RealTank(level=5.0)
        t = drive(twin, real, 0, 100, 25.0)
        real.run(120, 25.0)
        assert twin.sync_state(at(t + 60)) is SyncState.ESTIMATING
        points = twin.update(at(t + 120), real.read(), 25.0, "PYTHON_SIMULATED")
        est = [p for p in points if p["kind"] == "gap_estimate"]
        assert len(est) >= 20 and all("bridged_cm" in p and p["measured_cm"] is None for p in est)
        assert twin.gaps[-1]["duration_sec"] == 120
        assert abs(twin.gaps[-1]["terminal_error_cm"]) < 1.5
        assert twin.sync_state(at(t + 120)) is SyncState.SYNCED

    def test_sensor_fault_keeps_estimating(self):
        twin, real = new_twin(), RealTank()
        t = drive(twin, real, 0, 200, 25.0)
        for _ in range(10):
            real.run(5, 25.0)
            t += 5
            twin.update(at(t), None, 25.0, "PYTHON_SIMULATED")
        s = twin.state(at(t))
        assert s["sensor_fault"] and s["sync_state"] == "estimating"
        assert s["measured_level_cm"] is None
        assert s["estimated_level_cm"] == pytest.approx(real.h, abs=1.0)

    def test_long_unmetered_outage_is_declared_diverged(self):
        twin, real = new_twin(), RealTank()
        t = drive(twin, real, 0, 200, 25.0, metered=False)
        assert twin.state(at(t + 3 * 3600))["sync_state"] == "diverged"

    @pytest.mark.parametrize("fault,code", [({"outlet": 0.4}, "outlet_restricted"), ({"leak": 12.0}, "unexplained_loss"),
                                            ({}, "consistent")])
    def test_diagnosis(self, fault, code):
        twin, real = new_twin(), RealTank(level=20)
        t = drive(twin, real, 0, 200, 25.0)
        for k, v in fault.items():
            setattr(real, k, v)
        drive(twin, real, t, 300, 25.0)
        assert twin.diagnosis()["code"] == code

    def test_out_of_order_and_replayed_records_are_ignored(self):
        tanks = create_default_tanks()
        mgr = LiveTwinManager(tanks)
        mgr.observe("tank_01", at(10), 15.0, 25.0, "OBSERVED")
        mgr.observe("tank_01", at(5), 40.0, 25.0, "OBSERVED")
        assert mgr.state("tank_01", at(10))["estimated_level_cm"] == 15.0
        svc = IngestionService(MemoryStorage())
        svc.add_callback(mgr.ingest)
        svc.process_message({"device_id": "node_02", "zone_id": "zone_02", "sequence": 1, "water_level_cm": 20,
                             "timestamp": at(0).isoformat(), "source": "REPLAYED_HISTORICAL"})
        assert mgr.state("tank_02", at(10))["sync_state"] == "unsynced"

    def test_unsynced_twin_reports_no_numbers(self):
        s = new_twin().state(at(0))
        assert s["estimated_level_cm"] is None and s["sync_state"] == "unsynced"
        assert new_twin().forecast(60, at(0))["available"] is False


    def test_overflowing_tank_is_not_diagnosed_as_faulty(self):
        for seed in range(6):
            twin, rng = new_twin(), random.Random(seed)
            for i in range(400):  # 45 cm3/s settles above the 50 cm rim, so the tank stays full
                twin.update(at(5 * i), 50.0 + rng.gauss(0, 0.3), 45.0, "OBSERVED")
                assert twin.diagnosis()["code"] in ("consistent", "no_data")

    def test_month_long_gap_is_quick(self):
        twin = new_twin()
        twin.update(at(0), 20.0, 25.0, "OBSERVED")
        started = time.perf_counter()
        twin.update(at(30 * 86400), 31.0, 25.0, "OBSERVED")
        assert time.perf_counter() - started < 1.5
        assert twin.level == pytest.approx((25 / 4.5) ** 2, abs=0.3)


class TestForecast:
    def test_forecast_reaches_equilibrium_and_orders_thresholds(self):
        twin = new_twin()
        for i in range(5):
            twin.update(at(5 * i), 20.0, 40.0, "OBSERVED")
        f = twin.forecast(6000, at(20), inflow_cm3_s=30.0)
        assert f["points"][-1]["level_cm"] == pytest.approx((30 / 4.5) ** 2, rel=0.01)
        c = f["time_to_threshold_sec"]
        assert c["warning"] < c["critical"] and c["overflow"] is None
        widths = [p["upper_cm"] - p["lower_cm"] for p in f["points"]]
        assert widths[5] > widths[0]


class TestScenarioEngine:
    def setup_method(self):
        self.tanks = create_default_tanks()

    def run(self, duration=600.0, cascade=0.0, rain=None, **cases):
        return ts.simulate(self.tanks, ts.ScenarioRun(duration, cases, cascade, hourly_rain_mm=rain or []))

    def test_drain_down_matches_torricelli(self):
        r = self.run(200, tank_01=ts.TankCase(36.0, 0.0))["tanks"]["tank_01"]
        area = self.tanks["tank_01"].geometry.area_cm2
        exact = (6.0 - 4.5 * 200 / (2 * area)) ** 2
        assert r["summary"]["final_level_cm"] == pytest.approx(exact, abs=0.01)

    def test_blocked_outlet_fills_linearly(self):
        r = self.run(100, tank_01=ts.TankCase(10.0, 30.0, outlet_factor=0.0))["tanks"]["tank_01"]
        assert r["summary"]["final_level_cm"] == pytest.approx(10 + 3000 / self.tanks["tank_01"].geometry.area_cm2, abs=0.01)
        assert r["water_balance"]["outflow_cm3"] == 0

    @pytest.mark.parametrize("h0,q,outlet", [(15, 25, 1), (49, 80, 1), (30, 0, 1), (2, 0, 1), (20, 60, 0.3), (0, 10, 1)])
    def test_mass_balance(self, h0, q, outlet):
        r = self.run(1200, tank_01=ts.TankCase(h0, q, outlet))["tanks"]["tank_01"]
        assert r["water_balance"]["residual_pct_of_throughput"] < 0.1

    def test_cascade_conserves_water(self):
        cases = {"tank_01": ts.TankCase(20.0, 30.0), "tank_02": ts.TankCase(20.0, 0.0)}
        r = self.run(900, 1.0, **cases)["tanks"]
        released = r["tank_01"]["water_balance"]["outflow_cm3"] + r["tank_01"]["water_balance"]["overflow_cm3"]
        assert r["tank_02"]["water_balance"]["inflow_cm3"] == pytest.approx(released, rel=1e-4)

    def test_rainfall_volume_is_preserved(self):
        rain = ts.load_hourly_rainfall()
        assert rain["total_mm"] == pytest.approx(369.8, abs=0.1) and len(rain["hourly_mm"]) == 144
        f = ts.RainfallForcing(catchment_area_cm2=300, runoff_coefficient=0.8, time_compression=360)
        r = self.run(1440, rain=rain["hourly_mm"], tank_01=ts.TankCase(5.0, 0.0, rainfall=f))["tanks"]["tank_01"]
        assert r["water_balance"]["inflow_cm3"] == pytest.approx(rain["total_mm"] / 10 * 300 * 0.8, rel=0.001)

    def test_invalid_conditions_are_rejected(self):
        for case in (ts.TankCase(99, 10), ts.TankCase(10, -1), ts.TankCase(10, 10, 1.5)):
            with pytest.raises(ValueError):
                self.run(tank_01=case)


class TestConfigurationAndCalibration:
    def test_blind_zone_is_enforced(self):
        with pytest.raises(ValueError, match="blind zone"):
            TankGeometry("t", "n", "x", 19.54, 50.0, sensor_mount_height_cm=60.0, sensor_min_range_cm=20.0)

    def test_every_level_is_measurable(self):
        for m in create_default_tanks().values():
            g = m.geometry
            assert g.distance_from_level(g.max_height_cm) >= g.sensor_min_range_cm
            assert g.level_from_distance(g.distance_from_level(12.3)) == pytest.approx(12.3)

    def test_dry_samples_do_not_bias_k(self):
        area, k = 300.0, 4.5
        samples = [(float(t), max(0.0, 6.0 - k * t / (2 * area)) ** 2) for t in range(0, 1601, 50)]
        assert samples[-1][1] == 0.0
        assert calibrate_drain_down(samples, area).calibrated_k == pytest.approx(k, rel=1e-6)


def reading(seq, sec, level=15.0, node="node_01", **kw):
    h = 50.0 if node == "node_01" else 60.0
    return {"device_id": node, "zone_id": node.replace("node", "zone"), "sequence": seq,
            "timestamp": at(sec).isoformat(), "water_level_cm": level, "water_level_pct": 100 * level / h,
            "inflow_cm3_s": 25.0, "source": "OBSERVED", **kw}


@pytest.fixture
def svc():
    geos = {m.geometry.node_id: m.geometry for m in create_default_tanks().values()}
    return IngestionService(MemoryStorage(), tank_geometries=geos)


class TestIngestionReliability:
    def test_reboot_does_not_lose_readings(self, svc, tmp_path):
        store = SQLiteStorage(str(tmp_path / "t.db"))
        svc._storage = store
        for i in range(5):
            svc.process_message(reading(1000 + i, 5 * i))
        for i in range(5):  # rebooted: sequence starts again
            r = svc.process_message(reading(i, 60 + 5 * i))
            assert r is not None
        assert store.count() == 10
        assert svc.stats["sequence_resets"] == 1

    def test_same_message_on_two_topics_is_stored_once(self, svc):
        assert svc.process_message(reading(1, 0)) is not None
        assert svc.process_message(reading(1, 0)) is None
        assert svc._storage.count() == 1

    def test_late_backlog_is_stored_without_moving_live_state(self, svc):
        svc.process_message(reading(10, 100, 20.0))
        r = svc.process_message(reading(5, 50, 10.0))
        assert "late_arrival" in r.quality_flags
        assert svc.node_status["node_01"]["water_level_cm"] == 20.0

    def test_unsynced_clock_gets_arrival_time(self, svc):
        r = svc.process_message(reading(1, 0, timestamp="1970-01-01T00:00:12+00:00"))
        assert "clock_unsynced" in r.quality_flags
        assert (datetime.now(timezone.utc) - r.timestamp).total_seconds() < 5

    def test_naive_timestamp_is_utc(self, svc):
        r = svc.process_message(reading(1, 0, timestamp="2026-03-01T12:00:00"))
        assert r.timestamp == T0

    def test_impossible_level_is_invalid_and_raises_no_alarm(self, svc):
        r = svc.process_message(reading(1, 0, 75.0))
        assert r.sensor_status is SensorStatus.INVALID and "out_of_range" in r.quality_flags
        assert svc.alerts == []

    def test_non_finite_values_are_rejected(self, svc):
        assert svc.process_raw("x", b'{"device_id":"node_01","zone_id":"zone_01","sequence":1,'
                                    b'"timestamp":"2026-03-01T12:00:00Z","water_level_cm":NaN}') is None
        assert svc.stats["messages_invalid"] == 1

    def test_one_spike_does_not_alarm_but_a_confirmed_rise_does(self, svc):
        svc.process_message(reading(1, 0, 15.0))
        assert "rate_anomaly" in svc.process_message(reading(2, 5, 46.0)).quality_flags
        assert svc.alerts == []
        svc.process_message(reading(3, 10, 46.0))
        assert svc.alerts[-1].alert_level.value == "critical"

    def test_last_will_marks_node_offline_at_once(self, svc):
        now = datetime.now(timezone.utc)
        svc.process_message(reading(1, 0, timestamp=now.isoformat()))
        assert svc.get_node_freshness("node_01").freshness_state is FreshnessState.FRESH
        svc.process_status("s", b'{"device_id":"node_01","wifi":false,"mqtt":false}')
        assert svc.get_node_freshness("node_01").freshness_state is FreshnessState.OFFLINE

    @pytest.mark.parametrize("topic, claims", [
        ("nodes/node_02", {}),                          # another node's topic
        ("nodes/node_01", {"zone_id": "zone_02"}),      # own topic, another node's zone
        ("zones/zone_02", {}),
        ("zones/zone_02", {"zone_id": "zone_02"}),      # node_01 reporting for node_02's zone
        ("nodes/intruder", {"device_id": "intruder"}),  # unknown node claiming a known zone
    ])
    def test_payload_cannot_claim_another_identity(self, svc, topic, claims):
        for kind, handler in (("telemetry", svc.process_raw), ("alerts", svc.process_alert)):
            body = json.dumps({**reading(1, 0), "alert_level": "critical", **claims}).encode()
            assert handler(f"civictwin/v1/{topic}/{kind}", body) is None
        assert svc.stats["messages_misattributed"] == 2
        assert svc.alerts == [] and svc._storage.count() == 0

    def test_own_topics_are_accepted(self, svc):
        body = json.dumps(reading(1, 0)).encode()
        assert svc.process_raw("civictwin/v1/nodes/node_01/telemetry", body) is not None
        body = json.dumps(reading(2, 5)).encode()
        assert svc.process_raw("civictwin/v1/zones/zone_01/telemetry", body) is not None
        assert svc.process_status("civictwin/v1/zones/zone_01/status", b'{"device_id":"node_01"}')
        assert svc.process_status("civictwin/v1/zones/zone_02/status", b'{"device_id":"node_01"}') is None

    @pytest.mark.parametrize("payload", [
        b"[" * 200_000, b'{"sequence":' + b"9" * 5000 + b"}", b"[1]", b"null", b"\xff", b"{" + b" " * 20_000 + b"}",
        json.dumps(reading(10**30, 0)).encode(),
    ])
    def test_hostile_payload_is_counted_and_survived(self, svc, payload):
        assert svc.process_raw("civictwin/v1/nodes/node_01/telemetry", payload) is None
        assert svc.stats["messages_invalid"] == 1
        assert len(svc.get_recent_mqtt_messages()[0]["payload"]) <= 2000

    def test_an_error_does_not_end_the_mqtt_thread(self, svc, monkeypatch):
        monkeypatch.setattr(svc, "process_raw", lambda *_: 1 / 0)
        MQTTIngestionClient(svc)._on_message(None, None, SimpleNamespace(topic="a/telemetry", payload=b""))

    def test_non_finite_alert_is_refused(self, svc):
        assert svc.process_alert("x", b'{"device_id":"node_01","water_pct":1e999}') is None

    def test_level_and_percentage_describe_the_same_water(self, svc):
        r = svc.process_message(reading(1, 0, 10.0, water_level_pct=95.0))
        assert r.water_level_pct == 20.0 and "pct_mismatch" in r.quality_flags
        assert svc.alerts == []

    def test_level_without_percentage_still_alarms(self, svc):
        svc.process_message(reading(1, 0, 46.0, water_level_pct=None))
        assert svc.alerts[-1].alert_level.value == "critical"
        assert svc.get_health()["active_alerts"] == 1
        svc.process_message(reading(2, 60, 10.0))
        assert svc.get_health()["active_alerts"] == 0

    @pytest.mark.parametrize("inflow", [-5.0, 1e9, 1e308])
    def test_impossible_inflow_is_dropped_but_the_level_is_kept(self, svc, inflow):
        r = svc.process_message(reading(1, 0, inflow_cm3_s=inflow))
        assert r.inflow_cm3_s is None and r.water_level_cm == 15.0
        assert "inflow_out_of_range" in r.quality_flags

    def test_node_that_dies_after_a_bad_reading_goes_offline(self, svc):
        now = datetime.now(timezone.utc)
        svc.process_message(reading(1, 0, timestamp=now.isoformat(), sensor_status="invalid"))
        state = lambda later: svc.get_node_freshness("node_01", as_of=now + timedelta(seconds=later)).freshness_state  # noqa: E731
        assert state(5) is FreshnessState.INVALID
        assert state(600) is FreshnessState.OFFLINE

    def test_old_database_is_migrated_with_its_rows(self, tmp_path):
        path = str(tmp_path / "old.db")
        SQLiteStorage(path).close()
        con = sqlite3.connect(path)
        ddl = con.execute("SELECT sql FROM sqlite_master WHERE name='telemetry'").fetchone()[0]
        con.execute("DROP TABLE telemetry")
        con.execute(ddl.replace("UNIQUE(device_id, sequence, event_timestamp)", "UNIQUE(device_id, sequence)"))
        con.execute("INSERT INTO telemetry (device_id, zone_id, sequence, event_timestamp, ingestion_timestamp, "
                    "sensor_status, source) VALUES ('node_01','zone_01',1,'a','b','valid','OBSERVED')")
        con.commit()
        con.close()
        store = SQLiteStorage(path)
        assert store.count() == 1
        IngestionService(store).process_message(reading(1, 0))
        assert store.count() == 2
        assert store.get_database_stats()["journal_mode"] == "wal"


class TestServiceAndApi:
    def make(self, storage, path):
        return TwinService(create_default_tanks(), storage, TwinStore(path))

    def test_restart_restores_state_and_calibration(self, tmp_path):
        db = str(tmp_path / "t.db")
        storage = SQLiteStorage(db)
        ing, first = IngestionService(storage), self.make(storage, db)
        ing.add_callback(first.on_record)
        node = create_nodes(3)["node_01"]
        for i in range(60):
            ing.process_message(node.step(5.0, now=at(5 * i)))
        first.calibrate("tank_01", [0, 20, 40, 60], [36, 34.2, 32.46, 30.77], None, True)
        k = first.tanks["tank_01"].drainage_k
        first.manager.set_drainage_k("tank_01", 4.5)
        expected = first.manager.state("tank_01", at(300))["estimated_level_cm"]
        first.close()

        second = self.make(storage, db)
        second.start(now=at(300))
        assert second.tanks["tank_01"].drainage_k == pytest.approx(k)
        assert second.manager.state("tank_01", at(300))["estimated_level_cm"] == pytest.approx(expected, abs=0.3)

    def test_gap_estimates_never_enter_telemetry(self, tmp_path):
        db = str(tmp_path / "t.db")
        storage = SQLiteStorage(db)
        ing, s = IngestionService(storage), self.make(storage, db)
        ing.add_callback(s.on_record)
        for t in (0, 5, 10, 15, 200, 205):
            ing.process_message(reading(t, t))
        assert storage.count() == 6
        rows = s.store.estimates("tank_01", at(0), at(300))
        assert len(rows) > 20 and all(r["bridged_cm"] is not None for r in rows)

    def test_bad_drain_test_is_not_applied(self, tmp_path):
        s = self.make(MemoryStorage(), str(tmp_path / "t.db"))
        r = s.calibrate("tank_01", [0, 10, 20, 30, 40], [30, 12, 29, 11, 28], None, True)
        assert not r["applied"] and r["rejected_reason"]
        assert s.tanks["tank_01"].drainage_k == 4.5

    def test_buffered_outage_leaves_no_gap(self):
        node, twin = create_nodes(5)["node_01"], new_twin()
        node.network_down = False
        for i in range(60):
            node.network_down = 20 <= i < 40
            for r in node.outbox(node.step(5.0, now=at(5 * i))):
                twin.update(datetime.fromisoformat(r["timestamp"]), r["water_level_cm"], r["inflow_cm3_s"], "OBSERVED")
        assert not twin.gaps and twin.counters["assimilated"] == 60

    def test_other_sites_cannot_change_or_read_anything(self):
        url = "/api/showcase/node/node_09/pause"  # unknown node: 404 once past the guard
        with TestClient(app) as c:
            assert c.post(url).status_code == 404
            assert c.post(url, headers={"Origin": "http://testserver"}).status_code == 404
            assert c.post(url, headers={"Origin": "http://localhost:1880"}).status_code == 404
            for h in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}):
                assert c.post(url, headers=h).status_code == 403, h
            assert c.get("/health", headers={"Host": "rebind.example:8000"}).status_code == 403
        for host in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000", "192.168.1.20", "backend:8000"):
            assert is_allowed_host(host, {"backend"}), host
        for host in ("", "evil.example", "127.0.0.1.evil.example", "localhost.evil.example"):
            assert not is_allowed_host(host, {"backend"}), host

    def test_non_finite_request_is_refused_not_an_error(self):
        with TestClient(app, raise_server_exceptions=False) as c:
            r = c.post("/api/twin/scenario", content=b'{"duration_sec":NaN}', headers={"Content-Type": "application/json"})
            assert r.status_code == 422 and r.json()["detail"][0]["loc"]

    def test_endpoints(self):
        with TestClient(app) as c:
            tanks = c.get("/api/twin/state").json()["tanks"]
            assert [t["tank_id"] for t in tanks] == ["tank_01", "tank_02"]
            opts = c.get("/api/twin/scenarios").json()
            assert len(opts["reservoirs"]) == 5 and not opts["rainfall"]["is_gauge_observation"]
            spec = {"duration_sec": 600, "cascade_fraction": 0.5,
                    "tanks": {"tank_01": {"reservoir": "RedHills", "rainfall": {}}, "tank_02": {"outlet_factor": 0.2}}}
            r = c.post("/api/twin/scenario", json=spec)
            assert r.status_code == 200
            body = r.json()
            assert body["scenario"]["tanks"]["tank_01"]["summary"]["initial_level_cm"] == pytest.approx(36.59)
            assert body["difference"]["tank_02"]["peak_level_cm"] > 0
            assert c.post("/api/twin/scenario", json={"tanks": {"tank_09": {}}}).status_code == 422
            assert c.post("/api/twin/scenario", json={"tanks": {"tank_01": {"outlet_factor": 3}}}).status_code == 422
            for path in ("history", "forecast", "gaps", "estimates", "calibration"):
                assert c.get(f"/api/twin/tank_01/{path}").status_code == 200, path
                assert c.get(f"/api/twin/nope/{path}").status_code == 404
            assert c.post("/api/showcase/node/../x/pause").status_code in (404, 405)
            assert c.post("/api/showcase/node/node_09/pause").status_code == 404
            bad = {"tank_id": "tank_01", "times_sec": [0, 1, 2], "levels_cm": [3, 2]}
            assert c.post("/api/tank/calibrate", json=bad).status_code == 422
