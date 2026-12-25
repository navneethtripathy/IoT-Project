"""
CivicTwin-R — Calibrated Physical Tank Digital Twin

Implements the mass-balance ODE for a laboratory water tank with orifice discharge:
    dh/dt = (Q_in - k * sqrt(h)) / A

Where:
    h: water height (cm)
    Q_in: inlet flow rate (cm^3/s)
    k: calibrated orifice discharge coefficient (cm^2.5 / s)
    A: tank cross-sectional area (cm^2)

Provides:
  1. High-precision 4th-order Runge-Kutta (RK4) numerical integration with non-negativity constraints.
  2. Analytical drain-down test calibration for estimating k from empirical (t, h) measurements:
         2 * A * (sqrt(h_0) - sqrt(h_t)) = k * t
  3. Prediction vs. observation comparison (MAE, RMSE, error percentage).
  4. Physics-based missing-data reconstruction via dynamic simulation forward from initial conditions.
  5. Multi-tank support for dual-node laboratory setup (node_01 / tank_01, node_02 / tank_02).
"""

from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

logger = logging.getLogger("civictwin.tank_twin")

DEFAULT_TANK_CONFIG_PATH = Path(__file__).resolve().parent / "tanks.json"


@dataclass
class TankGeometry:
    """Dimensions and geometric properties of a cylindrical or uniform cross-section tank."""

    tank_id: str
    node_id: str
    name: str
    diameter_cm: float
    max_height_cm: float
    zone_id: str = ""
    short_name: str = ""
    context: str = ""
    sensor_mount_height_cm: Optional[float] = None
    sensor_min_range_cm: float = 2.0
    sensor_max_range_cm: float = 400.0
    sensor_noise_std_cm: float = 0.3
    area_cm2: float = field(init=False)
    warn_threshold_cm: float = field(init=False)
    crit_threshold_cm: float = field(init=False)

    def __post_init__(self):
        if self.diameter_cm <= 0:
            raise ValueError(f"Tank diameter must be strictly positive, got {self.diameter_cm}")
        if self.max_height_cm <= 0:
            raise ValueError(f"Tank max height must be strictly positive, got {self.max_height_cm}")
        if self.sensor_mount_height_cm is None:
            self.sensor_mount_height_cm = self.max_height_cm + self.sensor_min_range_cm
        if self.sensor_mount_height_cm - self.max_height_cm < self.sensor_min_range_cm:
            raise ValueError(
                f"{self.tank_id}: probe at {self.sensor_mount_height_cm} cm leaves less than the "
                f"{self.sensor_min_range_cm} cm blind zone above a {self.max_height_cm} cm tank; "
                "levels near the rim could not be measured"
            )
        radius = self.diameter_cm / 2.0
        self.area_cm2 = round(math.pi * (radius ** 2), 2)
        self.warn_threshold_cm = round(self.max_height_cm * 0.70, 2)
        self.crit_threshold_cm = round(self.max_height_cm * 0.85, 2)

    @property
    def capacity_cm3(self) -> float:
        return self.area_cm2 * self.max_height_cm

    def level_from_distance(self, distance_cm: float) -> float:
        """Water depth (cm) from a probe-to-surface distance, unclamped so faults stay visible."""
        return self.sensor_mount_height_cm - distance_cm

    def distance_from_level(self, level_cm: float) -> float:
        return self.sensor_mount_height_cm - level_cm

    def to_dict(self) -> dict:
        return {
            "tank_id": self.tank_id,
            "node_id": self.node_id,
            "zone_id": self.zone_id,
            "name": self.name,
            "short_name": self.short_name or self.name,
            "context": self.context,
            "capacity_cm3": round(self.capacity_cm3, 1),
            "sensor_mount_height_cm": self.sensor_mount_height_cm,
            "sensor_min_range_cm": self.sensor_min_range_cm,
            "sensor_max_range_cm": self.sensor_max_range_cm,
            "sensor_noise_std_cm": self.sensor_noise_std_cm,
            "diameter_cm": self.diameter_cm,
            "area_cm2": self.area_cm2,
            "max_height_cm": self.max_height_cm,
            "warn_threshold_cm": self.warn_threshold_cm,
            "crit_threshold_cm": self.crit_threshold_cm,
        }


@dataclass
class TankCalibrationResult:
    """Parameters and goodness-of-fit metrics from a drain-down test calibration."""

    tank_id: str
    calibrated_k: float
    r_squared: float
    h0_cm: float
    num_samples: int
    duration_sec: float
    sample_residuals: list[float] = field(default_factory=list)
    calibrated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = "success"
    message: str = "Drain-down test calibration converged successfully."
    rmse_cm: float = 0.0
    times_sec: list[float] = field(default_factory=list)
    measured_levels_cm: list[float] = field(default_factory=list)
    fitted_levels_cm: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "tank_id": self.tank_id,
            "calibrated_k": round(self.calibrated_k, 4),
            "r_squared": round(self.r_squared, 4),
            "h0_cm": round(self.h0_cm, 2),
            "num_samples": self.num_samples,
            "duration_sec": round(self.duration_sec, 2),
            "status": self.status,
            "message": self.message,
            "calibrated_at": self.calibrated_at,
            "rmse_cm": round(self.rmse_cm, 4),
            "times_sec": self.times_sec,
            "measured_levels_cm": self.measured_levels_cm,
            "fitted_levels_cm": self.fitted_levels_cm,
        }


class PhysicalTankModel:
    """Discrete-time physics simulation of a calibrated laboratory tank."""

    def __init__(
        self,
        geometry: TankGeometry,
        drainage_k: float,
        initial_level_cm: float = 10.0,
        default_q_in_cm3_s: float = 0.0,
    ):
        self.geometry = geometry
        self.drainage_k = max(0.0, drainage_k)
        self.current_level_cm = max(0.0, min(initial_level_cm, geometry.max_height_cm))
        self.default_q_in = max(0.0, default_q_in_cm3_s)
        self.step_count = 0
        self.time_elapsed_sec = 0.0

    @property
    def level_pct(self) -> float:
        if self.geometry.max_height_cm <= 0:
            return 0.0
        return (self.current_level_cm / self.geometry.max_height_cm) * 100.0

    def reset(self, initial_level_cm: Optional[float] = None):
        if initial_level_cm is not None:
            self.current_level_cm = max(0.0, min(initial_level_cm, self.geometry.max_height_cm))
        self.step_count = 0
        self.time_elapsed_sec = 0.0

    def dh_dt(self, h: float, q_in: float) -> float:
        """Instantaneous rate of change of water height dh/dt (cm/s)."""
        if not math.isfinite(h):
            raise ValueError(f"Water height h must be a finite number, got {h}")
        if not math.isfinite(q_in):
            raise ValueError(f"Inflow q_in must be a finite number, got {q_in}")

        if h <= 0.0:
            effective_discharge = 0.0
            net_inflow = max(0.0, q_in)
        else:
            effective_discharge = self.drainage_k * math.sqrt(h)
            net_inflow = q_in - effective_discharge

        return net_inflow / self.geometry.area_cm2

    @staticmethod
    def drain_down_analytical(h0_cm: float, t_sec: float, area_cm2: float, drainage_k: float) -> float:
        """
        Torricelli analytical drainage height at elapsed time t_sec with Q_in = 0:
            sqrt(h(t)) = sqrt(h0) - (k * t) / (2 * A)
        """
        if h0_cm <= 0.0 or area_cm2 <= 0.0:
            return 0.0
        val = math.sqrt(h0_cm) - (drainage_k * t_sec) / (2.0 * area_cm2)
        return max(0.0, val) ** 2

    def step_rk4(
        self,
        dt_sec: float,
        q_in: Optional[float] = None,
        sub_step: bool = False,
        round_digits: Optional[int] = 4,
    ) -> float:
        """
        Integrates the mass-balance ODE across dt_sec using Runge-Kutta 4th Order.
        Clamps solution strictly to [0.0, max_height_cm].

        Args:
            dt_sec: Integration time step (seconds).
            q_in: Instantaneous inflow rate (cm^3/s). Defaults to default_q_in.
            sub_step: If True and dt_sec > 0.5, subdivides into 0.5s sub-steps for stability.
            round_digits: Decimal precision to round output. None preserves full IEEE float.
        """
        if dt_sec <= 0:
            return self.current_level_cm

        inflow = self.default_q_in if q_in is None else max(0.0, q_in)

        if sub_step and dt_sec > 0.5:
            sub_dt = 0.5
            n_sub = max(1, int(math.ceil(dt_sec / sub_dt)))
            actual_sub_dt = dt_sec / n_sub
        else:
            n_sub = 1
            actual_sub_dt = dt_sec

        h = self.current_level_cm
        for _ in range(n_sub):
            k1 = self.dh_dt(h, inflow)
            k2 = self.dh_dt(h + 0.5 * actual_sub_dt * k1, inflow)
            k3 = self.dh_dt(h + 0.5 * actual_sub_dt * k2, inflow)
            k4 = self.dh_dt(h + actual_sub_dt * k3, inflow)

            h += (actual_sub_dt / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)
            h = max(0.0, min(h, self.geometry.max_height_cm))

        self.current_level_cm = round(h, round_digits) if round_digits is not None else h
        self.step_count += 1
        self.time_elapsed_sec += dt_sec
        return self.current_level_cm

    def simulate_trajectory(
        self,
        duration_sec: float,
        dt_sec: float = 1.0,
        q_in: Optional[float] = None,
        h0_cm: Optional[float] = None,
    ) -> list[dict]:
        """Simulates water-level evolution over a specified duration."""
        h_orig = self.current_level_cm
        if h0_cm is not None:
            self.current_level_cm = max(0.0, min(h0_cm, self.geometry.max_height_cm))

        points = []
        t = 0.0
        inflow = self.default_q_in if q_in is None else q_in

        points.append({
            "time_sec": 0.0,
            "level_cm": round(self.current_level_cm, 3),
            "level_pct": round(self.level_pct, 2),
            "q_in_cm3_s": round(inflow, 2),
            "q_out_cm3_s": round(self.drainage_k * math.sqrt(max(0.0, self.current_level_cm)), 2),
        })

        steps = int(duration_sec / dt_sec)
        for _ in range(steps):
            t += dt_sec
            h = self.step_rk4(dt_sec, inflow)
            points.append({
                "time_sec": round(t, 2),
                "level_cm": round(h, 3),
                "level_pct": round(self.level_pct, 2),
                "q_in_cm3_s": round(inflow, 2),
                "q_out_cm3_s": round(self.drainage_k * math.sqrt(max(0.0, h)), 2),
            })

        self.current_level_cm = h_orig
        return points

    def get_state(self) -> dict:
        return {
            "tank_id": self.geometry.tank_id,
            "node_id": self.geometry.node_id,
            "name": self.geometry.name,
            "current_level_cm": round(self.current_level_cm, 2),
            "current_level_pct": round(self.level_pct, 2),
            "max_height_cm": self.geometry.max_height_cm,
            "area_cm2": self.geometry.area_cm2,
            "drainage_k": round(self.drainage_k, 4),
            "warn_threshold_cm": self.geometry.warn_threshold_cm,
            "crit_threshold_cm": self.geometry.crit_threshold_cm,
            "step_count": self.step_count,
            "time_elapsed_sec": round(self.time_elapsed_sec, 2),
        }


def calibrate_drain_down(
    samples: Sequence[tuple[float, float]],
    area_cm2: float,
    tank_id: str = "tank_01",
) -> TankCalibrationResult:
    """
    Calibrates drainage coefficient k from an empirical drain-down test (Q_in = 0).

    Analytical Torricelli relationship:
        2 * A * (sqrt(h_0) - sqrt(h_t)) = k * t

    Fits linear regression through the origin (y = k * t) where:
        y_i = 2 * A * (sqrt(h_0) - sqrt(h_i))
        x_i = t_i
    """
    if area_cm2 <= 0.0:
        return TankCalibrationResult(
            tank_id=tank_id,
            calibrated_k=0.0,
            r_squared=0.0,
            h0_cm=0.0,
            num_samples=len(samples),
            duration_sec=0.0,
            status="error",
            message="Tank cross-sectional area must be strictly positive.",
        )

    # Filter valid finite sample points
    valid_samples = []
    for s in samples:
        if s is not None and len(s) == 2 and s[0] is not None and s[1] is not None:
            t, h = s
            if math.isfinite(t) and math.isfinite(h) and t >= 0.0 and h >= 0.0:
                valid_samples.append((float(t), float(h)))

    if len(valid_samples) < 3:
        return TankCalibrationResult(
            tank_id=tank_id,
            calibrated_k=0.0,
            r_squared=0.0,
            h0_cm=0.0,
            num_samples=len(valid_samples),
            duration_sec=0.0,
            status="error",
            message="At least 3 valid measurement points are required for calibration.",
        )

    # Sort strictly by time
    sorted_samples = sorted(valid_samples, key=lambda s: s[0])
    t0, h0 = sorted_samples[0]
    if h0 <= 0.0:
        return TankCalibrationResult(
            tank_id=tank_id,
            calibrated_k=0.0,
            r_squared=0.0,
            h0_cm=h0,
            num_samples=len(samples),
            duration_sec=0.0,
            status="error",
            message="Initial water level h0 must be greater than zero.",
        )

    # sqrt(h) stops being linear in t once the tank is empty, so samples logged after it ran dry
    # would flatten the fit and bias k low. The first dry sample is dropped too, because the tank
    # emptied at some unknown moment before it.
    dry_idx = next((i for i, (_, h) in enumerate(sorted_samples) if h <= 1e-6), None)
    if dry_idx is not None and dry_idx >= 3:
        sorted_samples = sorted_samples[:dry_idx]

    t_vals = []
    y_vals = []

    sqrt_h0 = math.sqrt(h0)
    for t_i, h_i in sorted_samples:
        rel_t = t_i - t0
        clamped_h = max(0.0, min(h_i, h0))
        y_i = 2.0 * area_cm2 * (sqrt_h0 - math.sqrt(clamped_h))
        t_vals.append(rel_t)
        y_vals.append(y_i)

    # OLS through origin: k = sum(x * y) / sum(x^2)
    sum_xy = sum(x * y for x, y in zip(t_vals, y_vals, strict=False))
    sum_xx = sum(x * x for x in t_vals)

    if sum_xx <= 1e-9:
        return TankCalibrationResult(
            tank_id=tank_id,
            calibrated_k=0.0,
            r_squared=0.0,
            h0_cm=h0,
            num_samples=len(samples),
            duration_sec=0.0,
            status="error",
            message="Time duration is zero; cannot compute slope.",
        )

    k = max(0.0, sum_xy / sum_xx)

    # Goodness-of-fit R^2
    y_mean = sum(y_vals) / len(y_vals)
    ss_tot = sum((y - y_mean) ** 2 for y in y_vals)
    ss_res = sum((y - k * x) ** 2 for x, y in zip(t_vals, y_vals, strict=False))
    r_squared = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-9 else 1.0

    residuals = [round(y - k * x, 4) for x, y in zip(t_vals, y_vals, strict=False)]
    duration = t_vals[-1] - t_vals[0]
    fitted = [max(0.0, sqrt_h0 - k * t / (2.0 * area_cm2)) ** 2 for t in t_vals]
    measured = [h for _, h in sorted_samples]
    rmse_cm = math.sqrt(sum((f - m) ** 2 for f, m in zip(fitted, measured, strict=True)) / len(fitted))

    return TankCalibrationResult(
        tank_id=tank_id,
        calibrated_k=k,
        r_squared=r_squared,
        h0_cm=h0,
        num_samples=len(sorted_samples),
        duration_sec=duration,
        sample_residuals=residuals,
        status="success",
        message="Calibration successful.",
        rmse_cm=rmse_cm,
        times_sec=t_vals,
        measured_levels_cm=measured,
        fitted_levels_cm=[round(f, 3) for f in fitted],
    )


def evaluate_tank_prediction(
    measured: Sequence[float],
    predicted: Sequence[float],
) -> dict:
    """Computes MAE, RMSE, Pearson correlation, and max absolute error."""
    if not measured or not predicted:
        return {
            "sample_count": 0,
            "mae_cm": 0.0,
            "rmse_cm": 0.0,
            "max_error_cm": 0.0,
            "mean_error_cm": 0.0,
            "correlation": 0.0,
        }

    n = min(len(measured), len(predicted))
    meas = measured[:n]
    pred = predicted[:n]

    errors = [p - m for p, m in zip(pred, meas, strict=False)]
    abs_errors = [abs(e) for e in errors]

    mae = sum(abs_errors) / n
    rmse = math.sqrt(sum(e ** 2 for e in errors) / n)
    max_err = max(abs_errors)
    mean_err = sum(errors) / n

    # Correlation
    m_mean = sum(meas) / n
    p_mean = sum(pred) / n
    cov = sum((m - m_mean) * (p - p_mean) for m, p in zip(meas, pred, strict=False))
    m_std = math.sqrt(sum((m - m_mean) ** 2 for m in meas))
    p_std = math.sqrt(sum((p - p_mean) ** 2 for p in pred))
    corr = (cov / (m_std * p_std)) if (m_std * p_std > 1e-9) else 1.0

    return {
        "sample_count": n,
        "mae_cm": round(mae, 4),
        "rmse_cm": round(rmse, 4),
        "max_error_cm": round(max_err, 4),
        "mean_error_cm": round(mean_err, 4),
        "correlation": round(corr, 4),
    }


def _parse_iso_dt(value: object) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def physical_validation_status(sources) -> str:
    """States whether an accuracy figure rests on hardware readings or on a simulated stream."""
    kinds = set(sources)
    if kinds and kinds <= {"OBSERVED"}:
        return "available (window contains physical sensor readings only)"
    if "OBSERVED" in kinds:
        return "partial (window mixes physical and simulated readings)"
    return "unavailable (simulated telemetry; no physical sensor readings in this window)"


def evaluate_telemetry_window(
    tank: PhysicalTankModel,
    records: Sequence[dict],
    q_in_override: Optional[float] = None,
) -> dict:
    """
    Evaluate digital-twin accuracy against time-stamped telemetry chronologically
    using causal inter-sample dt_sec and piecewise past inflow (zero future leakage).

    Separates:
      - One-step tracking accuracy (consecutive pairs within <= 30s)
      - Multi-step open-loop trajectory accuracy across the latest contiguous segment
      - Audit metadata disclosing discontinuities (pauses, test injections, reset_level jumps)
    """
    node_id = tank.geometry.node_id

    def _clean_rows(raw_rows: Sequence[dict], strict_device: bool) -> list[dict]:
        cleaned = []
        for r in raw_rows:
            if not isinstance(r, dict):
                continue
            dev = str(r.get("device_id") or "")
            if dev.startswith("chennai_historical"):
                continue
            if strict_device and dev and dev != node_id:
                continue
            flags = r.get("quality_flags") or []
            if isinstance(flags, str) and "live_integration_test" in flags:
                continue
            if isinstance(flags, (list, tuple)) and "live_integration_test" in flags:
                continue
            if str(r.get("sensor_status", "valid")).lower() != "valid":
                continue
            lvl = r.get("water_level_cm")
            if lvl is None or not math.isfinite(float(lvl)):
                continue
            ts = _parse_iso_dt(r.get("event_timestamp") or r.get("timestamp"))
            cleaned.append({
                "ts": ts,
                "ts_raw": str(r.get("event_timestamp") or r.get("timestamp") or ""),
                "level_cm": float(lvl),
                "inflow_cm3_s": float(r["inflow_cm3_s"]) if r.get("inflow_cm3_s") is not None else None,
                "source": str(r.get("source") or "PYTHON_SIMULATED"),
            })
        cleaned.sort(key=lambda item: item["ts"] if item["ts"] is not None else datetime.min.replace(tzinfo=timezone.utc))
        return cleaned

    series = _clean_rows(records, strict_device=True)
    if len(series) < 3:
        series = _clean_rows(records, strict_device=False)

    if len(series) < 3:
        return {"insufficient_records": True, "sample_count": len(series)}

    # Identify discontinuities (dt gap > 30 s, or the level was reset).
    # A reset is a shift that sensor noise plus an unmetered flow of twice the design inflow
    # cannot explain, and that the following reading confirms. A lone spike therefore still counts
    # as error instead of being excluded from the score.
    noise_cm = 6.0 * math.sqrt(2.0) * tank.geometry.sensor_noise_std_cm
    flow_cm_s = 2.0 * tank.default_q_in / tank.geometry.area_cm2

    def _is_reset(i: int, dt: float, offset: float) -> bool:
        if abs(offset) > 6.0:
            return True
        if abs(offset) <= noise_cm + flow_cm_s * dt or i + 1 >= len(series):
            return False
        before, here, after = (series[j]["level_cm"] for j in (i - 1, i, i + 1))
        returns_from_spike = i >= 2 and abs(here - series[i - 2]["level_cm"]) < abs(here - before)
        return not returns_from_spike and abs(after - here) < abs(after - before)

    step_sim = PhysicalTankModel(
        geometry=tank.geometry,
        drainage_k=tank.drainage_k,
        initial_level_cm=series[0]["level_cm"],
        default_q_in_cm3_s=tank.default_q_in,
    )
    break_indices: list[int] = [0]
    one_step_meas: list[float] = []
    one_step_pred: list[float] = []

    for idx in range(1, len(series)):
        prev_r = series[idx - 1]
        cur_r = series[idx]
        if prev_r["ts"] is not None and cur_r["ts"] is not None:
            dt_i = max(0.0, (cur_r["ts"] - prev_r["ts"]).total_seconds())
        else:
            dt_i = 5.0
        q_i = (
            q_in_override
            if q_in_override is not None
            else (prev_r["inflow_cm3_s"] if prev_r["inflow_cm3_s"] is not None else tank.default_q_in)
        )
        step_sim.reset(initial_level_cm=prev_r["level_cm"])
        pred_next = step_sim.step_rk4(dt_sec=min(dt_i, 300.0), q_in=q_i, sub_step=True)
        if dt_i > 30.0 or _is_reset(idx, dt_i, cur_r["level_cm"] - pred_next):
            break_indices.append(idx)
        else:
            one_step_meas.append(cur_r["level_cm"])
            one_step_pred.append(pred_next)

    seg_start = break_indices[-1]
    if len(series) - seg_start < 3 and len(break_indices) >= 2:
        # Prefer the longest contiguous clean segment (>=3 samples) when latest packet was a reset
        candidates = [
            (break_indices[k], (break_indices[k + 1] if k + 1 < len(break_indices) else len(series)))
            for k in range(len(break_indices))
        ]
        longest = max(candidates, key=lambda pair: pair[1] - pair[0])
        seg_start, seg_end = longest
    else:
        seg_end = len(series)

    segment = series[seg_start:seg_end]
    if len(segment) < 3:
        segment = series

    # Causal piecewise open-loop rollout across contiguous homogeneous segment
    open_sim = PhysicalTankModel(
        geometry=tank.geometry,
        drainage_k=tank.drainage_k,
        initial_level_cm=segment[0]["level_cm"],
        default_q_in_cm3_s=tank.default_q_in,
    )
    measured_levels = [round(segment[0]["level_cm"], 3)]
    predicted_levels = [round(segment[0]["level_cm"], 3)]
    times_sec = [0.0]
    inflows_used: list[float] = []
    elapsed = 0.0

    for idx in range(1, len(segment)):
        prev_r = segment[idx - 1]
        cur_r = segment[idx]
        if prev_r["ts"] is not None and cur_r["ts"] is not None:
            dt_i = max(0.0, (cur_r["ts"] - prev_r["ts"]).total_seconds())
        else:
            dt_i = 5.0
        q_i = (
            q_in_override
            if q_in_override is not None
            else (prev_r["inflow_cm3_s"] if prev_r["inflow_cm3_s"] is not None else tank.default_q_in)
        )
        inflows_used.append(q_i)
        elapsed += dt_i
        h_next = open_sim.step_rk4(dt_sec=min(dt_i, 300.0), q_in=q_i, sub_step=True)
        measured_levels.append(round(cur_r["level_cm"], 3))
        predicted_levels.append(round(h_next, 3))
        times_sec.append(round(elapsed, 2))

    multi_metrics = evaluate_tank_prediction(measured=measured_levels, predicted=predicted_levels)
    one_step_metrics = evaluate_tank_prediction(measured=one_step_meas, predicted=one_step_pred)

    return {
        "insufficient_records": False,
        **multi_metrics,
        "data_source": segment[0]["source"],
        "tank_id": tank.geometry.tank_id,
        "node_id": node_id,
        "measured_levels_cm": measured_levels,
        "predicted_levels_cm": predicted_levels,
        "times_sec": times_sec,
        "q_in_cm3_s": round(sum(inflows_used) / max(1, len(inflows_used)), 2) if inflows_used else tank.default_q_in,
        "one_step_tracking": one_step_metrics,
        "multi_step_prediction": {
            **multi_metrics,
            "segment_start_timestamp": segment[0]["ts_raw"],
            "segment_end_timestamp": segment[-1]["ts_raw"],
        },
        "discontinuities_isolated": max(0, len(break_indices) - 1),
        "raw_window_samples": len(series),
        "physical_validation": physical_validation_status(r["source"] for r in segment),
    }


def reconstruct_physics_based(
    series: list[Optional[float]],
    dt_sec: float,
    area_cm2: float,
    drainage_k: float,
    q_in_cm3_s: float,
    max_height_cm: float,
) -> list[Optional[float]]:
    """
    Reconstructs missing intervals in a water-level time series using forward integration
    of the calibrated mass-balance equation starting from the last valid observed state.

    Integrates:
        dh/dt = (Q_in - k * sqrt(h)) / A
    """
    result = list(series)
    geom = TankGeometry(
        tank_id="temp",
        node_id="temp",
        name="Temp Tank",
        diameter_cm=math.sqrt(4.0 * area_cm2 / math.pi),
        max_height_cm=max_height_cm,
    )
    sim = PhysicalTankModel(geometry=geom, drainage_k=drainage_k, default_q_in_cm3_s=q_in_cm3_s)

    last_valid_idx: Optional[int] = None
    last_valid_level: Optional[float] = None

    for i, val in enumerate(result):
        if val is not None:
            last_valid_idx = i
            last_valid_level = val
        elif last_valid_level is not None:
            # We are inside a missing gap!
            # Initialize simulator to the last valid observed state if this is the start of the gap
            if i - 1 == last_valid_idx:
                sim.current_level_cm = last_valid_level
            sim.step_rk4(dt_sec, q_in_cm3_s)
            result[i] = round(sim.current_level_cm, 3)

    return result


def load_tank_definitions(path: Optional[Path] = None) -> list[dict]:
    """Reads tank geometry and hydraulic parameters. TANK_CONFIG_PATH overrides the bundled file."""
    cfg_path = Path(path or os.getenv("TANK_CONFIG_PATH") or DEFAULT_TANK_CONFIG_PATH)
    with open(cfg_path, encoding="utf-8") as f:
        definitions = json.load(f)["tanks"]
    if not definitions:
        raise ValueError(f"No tanks defined in {cfg_path}")
    return definitions


def create_default_tanks(path: Optional[Path] = None) -> dict[str, PhysicalTankModel]:
    """Builds the laboratory tanks described in tanks.json, keyed by tank_id."""
    tanks: dict[str, PhysicalTankModel] = {}
    for d in load_tank_definitions(path):
        geometry = TankGeometry(
            tank_id=d["tank_id"],
            node_id=d["node_id"],
            zone_id=d["zone_id"],
            name=d["name"],
            short_name=d.get("short_name", d["name"]),
            context=d.get("context", ""),
            diameter_cm=d["diameter_cm"],
            max_height_cm=d["max_height_cm"],
            sensor_mount_height_cm=d.get("sensor_mount_height_cm"),
            sensor_min_range_cm=d.get("sensor_min_range_cm", 2.0),
            sensor_max_range_cm=d.get("sensor_max_range_cm", 400.0),
            sensor_noise_std_cm=d.get("sensor_noise_std_cm", 0.3),
        )
        tanks[geometry.tank_id] = PhysicalTankModel(
            geometry=geometry,
            drainage_k=d["drainage_k"],
            initial_level_cm=d["initial_level_cm"],
            default_q_in_cm3_s=d["default_q_in_cm3_s"],
        )
    return tanks
