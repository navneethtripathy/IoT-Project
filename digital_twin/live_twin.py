"""
CivicTwin-R — Live Tank Twin (state synchronisation)

Keeps one virtual tank locked to one physical (or simulated) tank by combining the mass-balance
model with incoming level readings in an extended Kalman filter.

State vector
    h : water level (cm)
    b : unmodelled flow (cm^3/s)

Process model
    dh/dt = (Q_metered + b - k*sqrt(h)) / A
    db/dt = random walk

The meaning of b depends on whether the node reports its inflow:
    metered node    Q_metered is the reported inflow, b is the volume flow the model cannot explain.
                    b > 0: water is staying in the tank (restricted outlet or unmetered inflow).
                    b < 0: water is leaving unaccounted for (leak).
    unmetered node  Q_metered is 0 and b *is* the inflow, inferred from the level record.

Between readings, and through sensor or network outages, the model runs forward on its own and the
variance grows, so every estimate carries its own uncertainty. Everything here is driven by event
timestamps and is deterministic for a given input sequence.
"""

from __future__ import annotations

import copy
import logging
import math
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable, Optional

from digital_twin.tank_twin import PhysicalTankModel, physical_validation_status

logger = logging.getLogger("civictwin.live_twin")


class SyncState(str, Enum):
    UNSYNCED = "unsynced"      # no reading has ever been assimilated
    SYNCED = "synced"          # tracking live readings
    ESTIMATING = "estimating"  # no usable reading; model is running open loop
    DIVERGED = "diverged"      # open loop for so long that the estimate is no longer informative


@dataclass(frozen=True)
class FilterSettings:
    level_process_var: float = 0.0004      # cm^2 per s, unmodelled ripple and integration error
    flow_process_var_metered: float = 0.05  # (cm^3/s)^2 per s
    flow_process_var_unmetered: float = 1.5
    initial_flow_var_metered: float = 4.0
    initial_flow_var_unmetered: float = 900.0
    gate_sigma: float = 5.0                # innovations beyond this are treated as sensor anomalies
    min_gate_cm: float = 1.5
    step_confirmations: int = 3            # consecutive agreeing outliers accepted as a real level step
    max_substep_sec: float = 1.0
    gap_factor: float = 2.5                # multiples of the normal reporting interval
    min_gap_sec: float = 10.0
    diverged_sigma_fraction: float = 0.10  # of tank height
    max_open_loop_sec: float = 6 * 3600.0
    max_gap_substeps: int = 86400          # gaps over a day use longer steps, so a month costs no more
    rim_margin_sigma: float = 3.0          # sensor noise below the rim within which overflow is assumed


@dataclass
class WaterBalance:
    """Cumulative volumes (cm^3) since the twin first synchronised."""

    start_volume: float = 0.0
    inflow: float = 0.0
    outflow: float = 0.0
    overflow: float = 0.0
    correction: float = 0.0  # net volume added or removed by assimilating readings

    def closure_error(self, current_volume: float) -> float:
        expected = self.start_volume + self.inflow - self.outflow - self.overflow + self.correction
        return current_volume - expected

    def to_dict(self, current_volume: float) -> dict:
        return {
            "start_volume_cm3": round(self.start_volume, 1),
            "current_volume_cm3": round(current_volume, 1),
            "storage_change_cm3": round(current_volume - self.start_volume, 1),
            "inflow_cm3": round(self.inflow, 1),
            "outflow_cm3": round(self.outflow, 1),
            "overflow_cm3": round(self.overflow, 1),
            "assimilation_correction_cm3": round(self.correction, 1),
            "closure_error_cm3": round(self.closure_error(current_volume), 3),
        }


class TankTwin:
    """Extended Kalman filter around one PhysicalTankModel. Not thread-safe; LiveTwinManager locks."""

    def __init__(
        self,
        model: PhysicalTankModel,
        settings: Optional[FilterSettings] = None,
        history_size: int = 4000,
    ):
        self.model = model
        self.geometry = model.geometry
        self.settings = settings or FilterSettings()
        self.level = model.current_level_cm
        self.flow_bias = 0.0
        self.p_hh = 1.0
        self.p_hb = 0.0
        self.p_bb = self.settings.initial_flow_var_unmetered
        self.metered_inflow: Optional[float] = None
        self.timestamp: Optional[datetime] = None
        self.last_reading_at: Optional[datetime] = None
        self.last_measured: Optional[float] = None
        self.last_innovation: Optional[float] = None
        self.source: Optional[str] = None
        self.sensor_fault = False
        self.balance = WaterBalance()
        self.synced_since: Optional[datetime] = None
        self.interval_sec = 5.0
        self.counters = {"assimilated": 0, "rejected_outliers": 0, "invalid_readings": 0,
                         "ignored_out_of_order": 0, "level_steps": 0}
        self._pending_outliers: list[float] = []
        self._intervals: deque[float] = deque(maxlen=15)
        self.history: deque[dict] = deque(maxlen=history_size)
        self.innovations: deque[float] = deque(maxlen=500)
        self._innovation_sources: deque[str] = deque(maxlen=500)
        self.gaps: deque[dict] = deque(maxlen=50)

    # ── model ────────────────────────────────────────────────────────────

    @property
    def is_metered(self) -> bool:
        return self.metered_inflow is not None

    @property
    def net_inflow(self) -> float:
        return (self.metered_inflow or 0.0) + self.flow_bias

    @property
    def outflow(self) -> float:
        return self.model.drainage_k * math.sqrt(max(0.0, self.level))

    @property
    def sigma(self) -> float:
        return math.sqrt(max(0.0, self.p_hh))

    @property
    def gap_threshold_sec(self) -> float:
        return max(self.settings.min_gap_sec, self.settings.gap_factor * self.interval_sec)

    def _propagate(self, dt: float, substep: Optional[float] = None) -> None:
        """Advance state, covariance and water balance by dt seconds."""
        if dt <= 0:
            return
        s = self.settings
        area = self.geometry.area_cm2
        k = self.model.drainage_k
        h_max = self.geometry.max_height_cm
        q_flow = s.flow_process_var_metered if self.is_metered else s.flow_process_var_unmetered
        n = max(1, math.ceil(dt / (substep or s.max_substep_sec)))
        step = dt / n
        for _ in range(n):
            q = self.net_inflow
            h0 = self.level
            # RK4 on the level; Simpson's rule over the same stages gives the outflow volume.
            f = self.model.dh_dt
            k1 = f(h0, q)
            k2 = f(h0 + 0.5 * step * k1, q)
            k3 = f(h0 + 0.5 * step * k2, q)
            k4 = f(h0 + step * k3, q)
            raw = h0 + step / 6.0 * (k1 + 2 * k2 + 2 * k3 + k4)
            clamped = min(max(raw, 0.0), h_max)
            overflow = max(0.0, raw - h_max) * area
            inflow = q * step
            # Outflow closes the step exactly while the tank is wetted; an emptying tank can only
            # release what it held.
            outflow = max(0.0, inflow - (clamped - h0) * area - overflow)
            if q < 0:  # a leak is water leaving, not negative inflow
                outflow -= inflow
                inflow = 0.0
                outflow = max(0.0, -(clamped - h0) * area - overflow)
            self.balance.inflow += inflow
            self.balance.outflow += outflow
            self.balance.overflow += overflow
            self.balance.correction += (clamped - h0) * area - (inflow - outflow - overflow)
            self.level = clamped

            a = -k / (2.0 * area * math.sqrt(max(clamped, 0.25)))
            phi = math.exp(a * step)
            gain = (math.expm1(a * step) / a if abs(a) > 1e-12 else step) / area
            p_hh = phi * phi * self.p_hh + 2 * phi * gain * self.p_hb + gain * gain * self.p_bb
            p_hb = phi * self.p_hb + gain * self.p_bb
            self.p_hh = p_hh + s.level_process_var * step
            self.p_hb = p_hb
            self.p_bb += q_flow * step

    def _set_metered(self, inflow: Optional[float]) -> None:
        s = self.settings
        if inflow is not None and self.metered_inflow is None:
            # Meter appeared: what b carried as inflow is now measured.
            self.flow_bias = 0.0
            self.p_bb, self.p_hb = s.initial_flow_var_metered, 0.0
        elif inflow is None and self.metered_inflow is not None:
            self.flow_bias += self.metered_inflow
            self.p_bb, self.p_hb = s.initial_flow_var_unmetered, 0.0
        self.metered_inflow = inflow

    # ── assimilation ─────────────────────────────────────────────────────

    def update(
        self,
        ts: datetime,
        level_cm: Optional[float],
        inflow_cm3_s: Optional[float] = None,
        source: str = "",
    ) -> list[dict]:
        """
        Assimilate one record. level_cm=None marks a delivered but unusable reading (sensor fault).
        Returns the history points this record produced.
        """
        if self.timestamp is not None and ts <= self.timestamp:
            self.counters["ignored_out_of_order"] += 1
            return []
        self.source = source or self.source

        if self.timestamp is None:
            if level_cm is None:
                self.counters["invalid_readings"] += 1
                self.sensor_fault = True
                return []
            return [self._initialise(ts, level_cm, inflow_cm3_s)]

        # A flow meter reports the mean over the interval that just ended, so the value drives the
        # propagation into this reading. After an outage it says nothing about the time in between;
        # the last known inflow is held across the gap and the new one applies from here on.
        after_gap = (ts - self.timestamp).total_seconds() > self.gap_threshold_sec
        if not after_gap:
            self._set_metered(inflow_cm3_s)
        points = self._advance_to(ts, usable=level_cm is not None)
        if level_cm is None:
            self.counters["invalid_readings"] += 1
            self.sensor_fault = True
            if after_gap:
                self._set_metered(inflow_cm3_s)
            point = self._point(ts, "gap_estimate", None)
            self.history.append(point)
            return points + [point]

        self.sensor_fault = False
        kind = self._correct(level_cm, source)
        if after_gap:
            self._set_metered(inflow_cm3_s)
        if kind != "outlier":
            bridged = self._close_gap(ts, level_cm)
            points = bridged or points
            self.last_reading_at = ts
        point = self._point(ts, kind, level_cm)
        self.history.append(point)
        self.model.current_level_cm = self.level
        return points + [point]

    def _initialise(self, ts: datetime, level: float, inflow: Optional[float]) -> dict:
        s = self.settings
        self.level = min(max(level, 0.0), self.geometry.max_height_cm)
        self.p_hh = self.geometry.sensor_noise_std_cm ** 2
        self.p_hb = 0.0
        self.metered_inflow = inflow
        if inflow is None:
            # Steady state is the least committal prior for an unknown inflow.
            self.flow_bias = self.model.drainage_k * math.sqrt(self.level)
            self.p_bb = s.initial_flow_var_unmetered
        else:
            self.flow_bias = 0.0
            self.p_bb = s.initial_flow_var_metered
        self.timestamp = self.last_reading_at = ts
        self.synced_since = ts
        self.last_measured = level
        self.last_innovation = None
        self.balance = WaterBalance(start_volume=self.level * self.geometry.area_cm2)
        self.model.current_level_cm = self.level
        self.counters["assimilated"] += 1
        point = self._point(ts, "synced", level)
        self.history.append(point)
        return point

    def _advance_to(self, ts: datetime, usable: bool) -> list[dict]:
        """Propagate to ts, recording open-loop estimates if the reporting interval was missed."""
        assert self.timestamp is not None
        dt = (ts - self.timestamp).total_seconds()
        since_reading = (ts - self.last_reading_at).total_seconds() if self.last_reading_at else dt
        points: list[dict] = []
        if dt > self.gap_threshold_sec:
            n = min(600, max(2, round(dt / self.interval_sec)))
            step = dt / n
            substep = max(self.settings.max_substep_sec, dt / self.settings.max_gap_substeps)
            for i in range(1, n):
                self._propagate(step, substep)
                p = self._point(self.timestamp + timedelta(seconds=step * i), "gap_estimate", None)
                points.append(p)
                self.history.append(p)
            self._propagate(step, substep)
        else:
            self._propagate(dt)
            if usable and since_reading <= self.gap_threshold_sec:
                self._intervals.append(dt)
                self.interval_sec = sorted(self._intervals)[len(self._intervals) // 2]
        self.timestamp = ts
        return points

    def _correct(self, level: float, source: str) -> str:
        s = self.settings
        r = self.geometry.sensor_noise_std_cm ** 2
        innovation = level - self.level
        s_var = self.p_hh + r
        self.last_measured = level
        self.last_innovation = innovation

        if abs(innovation) > max(s.min_gate_cm, s.gate_sigma * math.sqrt(s_var)):
            agrees = all(abs(level - prev) < 3.0 for prev in self._pending_outliers)
            self._pending_outliers = (self._pending_outliers if agrees else []) + [level]
            if len(self._pending_outliers) < s.step_confirmations:
                self.counters["rejected_outliers"] += 1
                return "outlier"
            # Several consecutive readings agree with each other and not with the model: the tank
            # really moved (refill, drain valve, manual reset). Restart from the reading.
            before = self.level
            self.level = min(max(level, 0.0), self.geometry.max_height_cm)
            self.balance.correction += (self.level - before) * self.geometry.area_cm2
            self.p_hh, self.p_hb = r, 0.0
            self.p_bb = (s.initial_flow_var_metered if self.is_metered else s.initial_flow_var_unmetered)
            if self.is_metered:
                self.flow_bias = 0.0
            self.counters["level_steps"] += 1
            self.counters["assimilated"] += 1
            self._pending_outliers = []
            return "level_step"

        self._pending_outliers = []
        self.innovations.append(innovation)
        self._innovation_sources.append(source)
        gain_h, gain_b = self.p_hh / s_var, self.p_hb / s_var
        # A full tank stays at its rim however much flows in, so the level says nothing about the flow.
        # Learning from it would report a leak or a blocked outlet that is not there.
        margin = s.rim_margin_sigma * self.geometry.sensor_noise_std_cm
        if self.is_metered and self.level >= self.geometry.max_height_cm - margin:
            gain_b = 0.0
        before = self.level
        self.level = min(max(self.level + gain_h * innovation, 0.0), self.geometry.max_height_cm)
        self.flow_bias += gain_b * innovation
        if not self.is_metered:
            self.flow_bias = max(0.0, self.flow_bias)
        self.balance.correction += (self.level - before) * self.geometry.area_cm2
        p_hh, p_hb, p_bb = self.p_hh, self.p_hb, self.p_bb
        self.p_hh = (1 - gain_h) * p_hh
        self.p_hb = (1 - gain_h) * p_hb
        self.p_bb = p_bb - gain_b * p_hb
        self.counters["assimilated"] += 1
        return "synced"

    def _close_gap(self, ts: datetime, measured: float) -> list[dict]:
        """If a gap just ended, score the open-loop estimate and bridge it to the new reading."""
        if self.last_reading_at is None:
            return []
        duration = (ts - self.last_reading_at).total_seconds()
        if duration <= self.gap_threshold_sec:
            return []
        start = self.last_reading_at
        start_iso, end_iso = start.isoformat(), ts.isoformat()
        terminal_error = -(self.last_innovation or 0.0)  # predicted minus measured
        bridged = []
        for p in reversed(self.history):
            if p["t"] <= start_iso:
                break
            if p["kind"] != "gap_estimate" or p["t"] >= end_iso:
                continue
            frac = (datetime.fromisoformat(p["t"]) - start).total_seconds() / duration
            p["bridged_cm"] = round(
                min(max(p["estimated_cm"] - frac * terminal_error, 0.0), self.geometry.max_height_cm), 3
            )
            bridged.append(p)
        self.gaps.append({
            "start": start_iso,
            "end": end_iso,
            "duration_sec": round(duration, 1),
            "estimated_points": len(bridged),
            "terminal_error_cm": round(terminal_error, 3),
            "measured_on_return_cm": round(measured, 3),
        })
        return bridged[::-1]

    # ── read side ────────────────────────────────────────────────────────

    def _point(self, ts: datetime, kind: str, measured: Optional[float]) -> dict:
        return {
            "t": ts.isoformat(),
            "kind": kind,
            "measured_cm": round(measured, 3) if measured is not None else None,
            "estimated_cm": round(self.level, 3),
            "sigma_cm": round(self.sigma, 3),
            "inflow_cm3_s": round(self.net_inflow, 2),
            "outflow_cm3_s": round(self.outflow, 2),
        }

    def _clone(self) -> "TankTwin":
        """Copy for open-loop look-ahead; shares nothing mutable with the live filter."""
        c = copy.copy(self)
        c.balance = copy.copy(self.balance)
        c.model = copy.copy(self.model)
        return c

    def sync_state(self, now: datetime, sigma: Optional[float] = None) -> SyncState:
        if self.last_reading_at is None:
            return SyncState.UNSYNCED
        age = (now - self.last_reading_at).total_seconds()
        if age <= self.gap_threshold_sec and not self.sensor_fault:
            return SyncState.SYNCED
        limit = self.settings.diverged_sigma_fraction * self.geometry.max_height_cm
        if (sigma if sigma is not None else self.sigma) > limit or age > self.settings.max_open_loop_sec:
            return SyncState.DIVERGED
        return SyncState.ESTIMATING

    def _look_ahead(self, now: datetime) -> "TankTwin":
        c = self._clone()
        if self.timestamp is not None:
            dt = (now - self.timestamp).total_seconds()
            c._propagate(min(max(dt, 0.0), self.settings.max_open_loop_sec))
        return c

    def diagnosis(self) -> dict:
        """Explains persistent disagreement between metered flow and observed level."""
        if self.last_reading_at is None:
            return {"code": "no_data", "text": "No readings assimilated yet."}
        sd = math.sqrt(max(self.p_bb, 1e-9))
        b, h = self.flow_bias, self.level
        if not self.is_metered:
            return {"code": "inflow_inferred",
                    "text": "Node reports no inflow; inflow is inferred from the level record.",
                    "unmodelled_flow_cm3_s": None, "effective_k": None}
        k_eff = self.model.drainage_k - b / math.sqrt(h) if h > 1.0 else None
        out = {"unmodelled_flow_cm3_s": round(b, 2), "flow_sigma_cm3_s": round(sd, 2),
               "effective_k": round(k_eff, 3) if k_eff is not None else None}
        significant = abs(b) > 3 * sd and abs(b) > max(2.0, 0.1 * self.outflow)
        if significant and b > 0:
            return {**out, "code": "outlet_restricted",
                    "text": "Level is higher than the metered inflow explains: "
                            "restricted outlet or unmetered inflow."}
        if significant:
            return {**out, "code": "unexplained_loss",
                    "text": "Level is lower than the metered inflow explains: "
                            "leak, or outlet flowing faster than calibrated."}
        return {**out, "code": "consistent", "text": "Metered flow and level agree with the calibrated model."}

    def accuracy(self) -> dict:
        """Prediction error of each reading before it was assimilated (one step ahead)."""
        e = list(self.innovations)
        if not e:
            return {"sample_count": 0, "mae_cm": None, "rmse_cm": None, "bias_cm": None, "max_error_cm": None,
                    "physical_validation": physical_validation_status([])}
        n = len(e)
        return {
            "sample_count": n,
            "mae_cm": round(sum(map(abs, e)) / n, 4),
            "rmse_cm": round(math.sqrt(sum(x * x for x in e) / n), 4),
            "bias_cm": round(-sum(e) / n, 4),  # predicted minus measured
            "max_error_cm": round(max(map(abs, e)), 4),
            "physical_validation": physical_validation_status(self._innovation_sources),
        }

    def state(self, now: Optional[datetime] = None) -> dict:
        now = now or datetime.now(timezone.utc)
        ahead = self._look_ahead(now)
        state = self.sync_state(now, ahead.sigma)
        geo = self.geometry
        base = {
            **geo.to_dict(),
            "drainage_k": round(self.model.drainage_k, 4),
            "design_inflow_cm3_s": self.model.default_q_in,
            "sync_state": state.value,
            "sensor_fault": self.sensor_fault,
            "as_of": now.isoformat(),
            "last_reading_at": self.last_reading_at.isoformat() if self.last_reading_at else None,
            "reading_age_sec": (round(max(0.0, (now - self.last_reading_at).total_seconds()), 1)
                                if self.last_reading_at else None),
            "reporting_interval_sec": round(self.interval_sec, 1),
            "telemetry_source": self.source,
            "counters": dict(self.counters),
        }
        if state is SyncState.UNSYNCED:
            return {**base, "measured_level_cm": None, "estimated_level_cm": None, "estimated_level_pct": None,
                    "sigma_cm": None, "inflow_cm3_s": None, "outflow_cm3_s": None, "volume_cm3": None,
                    "inflow_basis": None, "net_rate_cm_min": None, "equilibrium_level_cm": None,
                    "last_innovation_cm": None, "diagnosis": self.diagnosis(), "water_balance": None,
                    "accuracy": self.accuracy()}
        q, k = ahead.net_inflow, self.model.drainage_k
        volume = ahead.level * geo.area_cm2
        return {
            **base,
            "measured_level_cm": (round(self.last_measured, 2)
                                  if state is SyncState.SYNCED and self.last_measured is not None else None),
            "estimated_level_cm": round(ahead.level, 2),
            "estimated_level_pct": round(100 * ahead.level / geo.max_height_cm, 2),
            "sigma_cm": round(ahead.sigma, 3),
            "volume_cm3": round(volume, 1),
            "inflow_cm3_s": round(q, 2),
            "inflow_basis": "metered" if self.is_metered else "inferred",
            "outflow_cm3_s": round(ahead.outflow, 2),
            "net_rate_cm_min": round(60 * ahead.model.dh_dt(ahead.level, q), 3),
            "equilibrium_level_cm": round((max(q, 0.0) / k) ** 2, 2) if k > 0 else None,
            "last_innovation_cm": round(self.last_innovation, 3) if self.last_innovation is not None else None,
            "diagnosis": self.diagnosis(),
            "water_balance": ahead.balance.to_dict(volume),
            "accuracy": self.accuracy(),
        }

    def recent_history(self, since: datetime, now: datetime, max_points: int = 720) -> list[dict]:
        """History since a time, extended with open-loop estimates up to now if readings stopped."""
        since_iso = since.isoformat()
        points = [p for p in self.history if p["t"] >= since_iso]
        if self.timestamp is not None:
            dt = min((now - self.timestamp).total_seconds(), self.settings.max_open_loop_sec)
            if dt > self.gap_threshold_sec:
                c = self._clone()
                n = min(240, max(2, round(dt / self.interval_sec)))
                for i in range(1, n + 1):
                    c._propagate(dt / n)
                    t = self.timestamp + timedelta(seconds=dt / n * i)
                    if t >= since:
                        points.append(c._point(t, "gap_estimate", None))
        if len(points) > max_points:
            stride = math.ceil(len(points) / max_points)
            # Never thin out the rare events that explain the trace.
            points = [p for i, p in enumerate(points)
                      if i % stride == 0 or p["kind"] in ("outlier", "level_step") or i == len(points) - 1]
        return points

    def forecast(self, horizon_sec: float, now: Optional[datetime] = None,
                 inflow_cm3_s: Optional[float] = None, points: int = 60) -> dict:
        """Forward projection from the current estimate with a growing 95 % band."""
        now = now or datetime.now(timezone.utc)
        if self.timestamp is None:
            return {"available": False, "reason": "Twin has not synchronised with any reading yet."}
        c = self._look_ahead(now)
        if inflow_cm3_s is not None:
            c._set_metered(max(0.0, inflow_cm3_s))
            c.flow_bias = 0.0
        geo = self.geometry
        out, crossings = [], {"warning": None, "critical": None, "overflow": None}
        limits = {"warning": geo.warn_threshold_cm, "critical": geo.crit_threshold_cm,
                  "overflow": geo.max_height_cm - 1e-6}

        def record(t: float) -> None:
            for name, limit in limits.items():
                if crossings[name] is None and c.level >= limit:
                    crossings[name] = round(t, 1)
            out.append({
                "t_sec": round(t, 1),
                "level_cm": round(c.level, 3),
                "lower_cm": round(max(0.0, c.level - 1.96 * c.sigma), 3),
                "upper_cm": round(min(geo.max_height_cm, c.level + 1.96 * c.sigma), 3),
            })

        record(0.0)
        for i in range(1, points + 1):
            c._propagate(horizon_sec / points)
            record(horizon_sec / points * i)
        return {
            "available": True,
            "tank_id": geo.tank_id,
            "issued_at": now.isoformat(),
            "horizon_sec": horizon_sec,
            "assumed_inflow_cm3_s": round(c.net_inflow, 2),
            "inflow_assumption": "held at specified value" if inflow_cm3_s is not None else "held at current estimate",
            "points": out,
            "time_to_threshold_sec": crossings,
            "provenance": "DIGITAL_TWIN",
        }


class LiveTwinManager:
    """Thread-safe owner of every TankTwin; fed by the ingestion service."""

    # Replayed or model-generated records must never steer the live twin.
    LIVE_SOURCES = frozenset({"OBSERVED", "WOKWI_SIMULATED", "PYTHON_SIMULATED"})

    def __init__(
        self,
        tanks: dict[str, PhysicalTankModel],
        settings: Optional[FilterSettings] = None,
        on_points: Optional[Callable[[str, list[dict]], None]] = None,
    ):
        self._settings = settings
        self._tanks = tanks
        self._lock = threading.RLock()
        self._on_points = on_points
        self._twins = {tid: TankTwin(model, settings) for tid, model in tanks.items()}
        self._by_node = {m.geometry.node_id: tid for tid, m in tanks.items()}

    def tank_for_node(self, node_id: str) -> Optional[str]:
        return self._by_node.get(node_id)

    @property
    def tank_ids(self) -> list[str]:
        return list(self._twins)

    def ingest(self, record, persist: bool = True) -> None:
        """Ingestion callback. Accepts IngestedTelemetry."""
        tank_id = self._by_node.get(record.device_id)
        source = getattr(record.source, "value", str(record.source))
        if tank_id is None or source not in self.LIVE_SOURCES:
            return
        status = getattr(record.sensor_status, "value", str(record.sensor_status))
        usable = status in ("valid", "simulated") and record.water_level_cm is not None
        self.observe(tank_id, record.timestamp, record.water_level_cm if usable else None,
                     record.inflow_cm3_s, source, persist=persist)

    def observe(self, tank_id: str, ts: datetime, level_cm: Optional[float],
                inflow_cm3_s: Optional[float], source: str, persist: bool = True) -> None:
        with self._lock:
            points = self._twins[tank_id].update(ts, level_cm, inflow_cm3_s, source)
            points = [dict(p) for p in points]
        if persist and points and self._on_points:
            try:
                self._on_points(tank_id, points)
            except Exception:
                logger.exception("Persisting twin state for %s failed", tank_id)

    def restore(self, tank_id: str, rows: list[dict]) -> int:
        """Rebuild filter state from stored telemetry (oldest first) after a restart."""
        n = 0
        for r in rows:
            if r.get("source") not in self.LIVE_SOURCES or not r.get("event_timestamp"):
                continue
            ts = datetime.fromisoformat(r["event_timestamp"])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            level = r.get("water_level_cm") if r.get("sensor_status") in ("valid", "simulated") else None
            self.observe(tank_id, ts, level, r.get("inflow_cm3_s"), r["source"], persist=False)
            n += 1
        return n

    def restart(self, tank_id: str) -> None:
        """Forget one tank's state. Used when its readings start coming from a different tank or rig."""
        with self._lock:
            self._twins[tank_id] = TankTwin(self._tanks[tank_id], self._settings)

    def set_drainage_k(self, tank_id: str, k: float) -> None:
        with self._lock:
            self._twins[tank_id].model.drainage_k = k

    def state(self, tank_id: str, now: Optional[datetime] = None) -> dict:
        with self._lock:
            return self._twins[tank_id].state(now)

    def states(self, now: Optional[datetime] = None) -> list[dict]:
        with self._lock:
            return [t.state(now) for t in self._twins.values()]

    def history(self, tank_id: str, minutes: float, max_points: int = 720,
                now: Optional[datetime] = None) -> list[dict]:
        now = now or datetime.now(timezone.utc)
        with self._lock:
            return self._twins[tank_id].recent_history(now - timedelta(minutes=minutes), now, max_points)

    def gaps(self, tank_id: str) -> list[dict]:
        with self._lock:
            return [dict(g) for g in self._twins[tank_id].gaps]

    def forecast(self, tank_id: str, horizon_sec: float, inflow_cm3_s: Optional[float] = None,
                 now: Optional[datetime] = None) -> dict:
        with self._lock:
            return self._twins[tank_id].forecast(horizon_sec, now, inflow_cm3_s)
