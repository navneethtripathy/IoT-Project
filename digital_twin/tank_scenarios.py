"""
CivicTwin-R — Two-Tank Scenario Engine

Answers "what would happen to these tanks if ..." with the same mass balance the live twin uses:

    A dh/dt = Q_in(t) - f * k * sqrt(h)        overflow when h reaches the rim

f is the outlet factor (1 = calibrated outlet, 0 = fully blocked). Outflow is integrated
independently of the level, so the reported balance residual is a real check on the integration and
not zero by construction.

Rainfall-driven runs scale a historical hyetograph to the bench:

    Q_in(t) = C * i(t) * A_c * s

with runoff coefficient C, rainfall intensity i, effective catchment area A_c and time compression s
(s hours of rain per bench hour). This is a volume-consistent bench analogue. It is not a hydraulic
model of any Chennai catchment.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from digital_twin.tank_twin import PhysicalTankModel

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "processed"
RAINFALL_CSV = DATA_DIR / "chennai_michaung_hourly.csv"
RESERVOIR_CSV = DATA_DIR / "chennai_reservoirs.csv"

MAX_DURATION_SEC = 6 * 3600.0
MAX_OUTPUT_POINTS = 600


@dataclass(frozen=True)
class RainfallForcing:
    catchment_area_cm2: float = 300.0
    runoff_coefficient: float = 0.8
    time_compression: float = 360.0  # one hour of rain every ten bench seconds

    def inflow_series(self, hourly_mm: list[float]) -> Callable[[float], float]:
        """Returns Q_in(t) in cm^3/s for a list of hourly rainfall depths."""
        step = 3600.0 / self.time_compression
        flows = [mm / 10.0 * self.catchment_area_cm2 * self.runoff_coefficient / step for mm in hourly_mm]

        def q(t: float) -> float:
            i = int(t // step)
            return flows[i] if 0 <= i < len(flows) else 0.0

        return q

    def duration_sec(self, hours: int) -> float:
        return hours * 3600.0 / self.time_compression


@dataclass
class TankCase:
    """Conditions applied to one tank. Inflow is base_inflow plus rainfall, if any."""

    initial_level_cm: float
    inflow_cm3_s: float
    outlet_factor: float = 1.0
    rainfall: Optional[RainfallForcing] = None


@dataclass
class ScenarioRun:
    duration_sec: float
    cases: dict[str, TankCase]
    cascade_fraction: float = 0.0  # share of the first tank's discharge routed into the second
    dt_sec: float = 1.0
    hourly_rain_mm: list[float] = field(default_factory=list)

    def validate(self, tanks: dict[str, PhysicalTankModel]) -> None:
        if not 0 < self.duration_sec <= MAX_DURATION_SEC:
            raise ValueError(f"duration_sec must be in (0, {MAX_DURATION_SEC:.0f}]")
        if not 0.0 <= self.cascade_fraction <= 1.0:
            raise ValueError("cascade_fraction must be between 0 and 1")
        for tid, c in self.cases.items():
            if tid not in tanks:
                raise ValueError(f"unknown tank '{tid}'")
            h_max = tanks[tid].geometry.max_height_cm
            if not 0.0 <= c.initial_level_cm <= h_max:
                raise ValueError(f"{tid}: initial level must be between 0 and {h_max} cm")
            if c.inflow_cm3_s < 0:
                raise ValueError(f"{tid}: inflow must not be negative")
            if not 0.0 <= c.outlet_factor <= 1.0:
                raise ValueError(f"{tid}: outlet_factor must be between 0 (blocked) and 1 (calibrated)")
            if c.rainfall is not None and not self.hourly_rain_mm:
                raise ValueError("rainfall forcing requested without a rainfall series")


def _integrate_step(h: float, q: float, k: float, area: float, h_max: float, dt: float) -> tuple[float, float, float]:
    """One RK4 step. Returns (level, outflow volume, overflow volume)."""

    def out(level: float) -> float:
        return k * math.sqrt(max(level, 0.0))

    def f(level: float) -> float:
        rate = (q - out(level)) / area
        return max(rate, 0.0) if level <= 0 else rate

    k1 = f(h)
    h2 = h + 0.5 * dt * k1
    k2 = f(h2)
    h3 = h + 0.5 * dt * k2
    k3 = f(h3)
    h4 = h + dt * k3
    k4 = f(h4)
    raw = h + dt / 6.0 * (k1 + 2 * k2 + 2 * k3 + k4)
    outflow = dt / 6.0 * (out(h) + 2 * out(h2) + 2 * out(h3) + out(h4))
    outflow = min(outflow, h * area + q * dt)  # an emptying tank cannot release more than it holds
    level = min(max(raw, 0.0), h_max)
    return level, outflow, max(0.0, raw - h_max) * area


def simulate(tanks: dict[str, PhysicalTankModel], run: ScenarioRun) -> dict:
    """Integrates every tank in run.cases and returns series plus a volume account per tank."""
    run.validate(tanks)
    order = [tid for tid in tanks if tid in run.cases]
    n = max(1, math.ceil(run.duration_sec / run.dt_sec))
    dt = run.duration_sec / n
    stride = max(1, math.ceil(n / MAX_OUTPUT_POINTS))

    work = {}
    for tid in order:
        c, geo = run.cases[tid], tanks[tid].geometry
        rain_q = c.rainfall.inflow_series(run.hourly_rain_mm) if c.rainfall else None
        work[tid] = {
            "h": c.initial_level_cm, "peak": c.initial_level_cm, "peak_t": 0.0, "in": 0.0, "out": 0.0, "over": 0.0,
            "above_crit": 0.0, "t_warn": None, "t_crit": None, "t_over": None, "rain_q": rain_q, "geo": geo,
            "k": tanks[tid].drainage_k * c.outlet_factor,
            "series": {"level_cm": [], "inflow_cm3_s": [], "outflow_cm3_s": [], "overflow_cm3": []},
        }
    times: list[float] = []

    def mark(w: dict, t: float) -> None:
        geo = w["geo"]
        for key, limit in (("t_warn", geo.warn_threshold_cm), ("t_crit", geo.crit_threshold_cm)):
            if w[key] is None and w["h"] >= limit:
                w[key] = t

    def record(t: float, inflow: dict[str, float]) -> None:
        times.append(round(t, 2))
        for tid in order:
            w = work[tid]
            s = w["series"]
            s["level_cm"].append(round(w["h"], 3))
            s["inflow_cm3_s"].append(round(inflow[tid], 2))
            s["outflow_cm3_s"].append(round(w["k"] * math.sqrt(w["h"]), 2))
            s["overflow_cm3"].append(round(w["over"], 1))

    for i in range(n):
        t = i * dt
        released = 0.0  # volume leaving the upstream tank during this step
        inflow: dict[str, float] = {}
        before = {tid: work[tid]["h"] for tid in order}
        steps = {}
        for pos, tid in enumerate(order):
            w, c = work[tid], run.cases[tid]
            q = c.inflow_cm3_s + (w["rain_q"](t) if w["rain_q"] else 0.0)
            if pos > 0:
                q += run.cascade_fraction * released / dt
            h, out, over = _integrate_step(w["h"], q, w["k"], w["geo"].area_cm2, w["geo"].max_height_cm, dt)
            released = out + over
            inflow[tid] = q
            steps[tid] = (h, out, over, q)
        if i == 0:
            for tid in order:
                mark(work[tid], 0.0)
        if i % stride == 0:
            record(t, inflow)
        for tid in order:
            w = work[tid]
            h, out, over, q = steps[tid]
            w["h"] = h
            w["in"] += q * dt
            w["out"] += out
            w["over"] += over
            if h > w["peak"]:
                w["peak"], w["peak_t"] = h, t + dt
            if over > 0 and w["t_over"] is None:
                w["t_over"] = t + dt
            if before[tid] >= w["geo"].crit_threshold_cm:
                w["above_crit"] += dt
            mark(w, t + dt)
    record(run.duration_sec, inflow)

    result = {}
    for tid in order:
        w, geo, c = work[tid], work[tid]["geo"], run.cases[tid]
        storage_change = (w["h"] - c.initial_level_cm) * geo.area_cm2
        residual = storage_change - (w["in"] - w["out"] - w["over"])
        throughput = max(w["in"] + c.initial_level_cm * geo.area_cm2, 1.0)
        result[tid] = {
            "tank_id": tid,
            "series": w["series"],
            "summary": {
                "initial_level_cm": round(c.initial_level_cm, 2),
                "final_level_cm": round(w["h"], 2),
                "peak_level_cm": round(w["peak"], 2),
                "peak_level_pct": round(100 * w["peak"] / geo.max_height_cm, 1),
                "time_of_peak_sec": round(w["peak_t"], 1),
                "time_to_warning_sec": w["t_warn"],
                "time_to_critical_sec": w["t_crit"],
                "time_to_overflow_sec": w["t_over"],
                "time_above_critical_sec": round(w["above_crit"], 1),
                "outlet_k": round(w["k"], 4),
            },
            "water_balance": {
                "inflow_cm3": round(w["in"], 1),
                "outflow_cm3": round(w["out"], 1),
                "overflow_cm3": round(w["over"], 1),
                "storage_change_cm3": round(storage_change, 1),
                "residual_cm3": round(residual, 4),
                "residual_pct_of_throughput": round(100 * abs(residual) / throughput, 5),
            },
        }
    return {"times_sec": times, "dt_sec": round(dt, 4), "duration_sec": run.duration_sec, "tanks": result}


def compare(baseline: dict, scenario: dict) -> dict:
    """Scenario minus baseline for the figures a reader decides on."""
    out = {}
    for tid, s in scenario["tanks"].items():
        b = baseline["tanks"].get(tid)
        if b is None:
            continue
        out[tid] = {
            "peak_level_cm": round(s["summary"]["peak_level_cm"] - b["summary"]["peak_level_cm"], 2),
            "final_level_cm": round(s["summary"]["final_level_cm"] - b["summary"]["final_level_cm"], 2),
            "overflow_cm3": round(s["water_balance"]["overflow_cm3"] - b["water_balance"]["overflow_cm3"], 1),
            "time_above_critical_sec": round(
                s["summary"]["time_above_critical_sec"] - b["summary"]["time_above_critical_sec"], 1
            ),
        }
    return out


# ── historical inputs ────────────────────────────────────────────────────

def load_hourly_rainfall(path: Path = RAINFALL_CSV) -> dict:
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    hourly = [float(r["hourly_precipitation_mm"]) for r in rows]
    return {
        "event": "Cyclone Michaung, 1 to 6 December 2023",
        "source": "Open-Meteo archive (ERA5 reanalysis), Chennai grid point",
        "is_gauge_observation": False,
        "timestamps_local": [r["timestamp_local"] for r in rows],
        "hourly_mm": hourly,
        "total_mm": round(sum(hourly), 1),
        "peak_mm_h": max(hourly, default=0.0),
    }


def load_reservoirs(path: Path = RESERVOIR_CSV) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [
            {
                "name": r["reservoir_name"].strip(),
                "fill_pct": float(r["storage_fill_pct"]),
                "gross_capacity_mcm": float(r["storage_capacity_gross_mcm"]),
                "live_capacity_mcm": float(r["storage_capacity_live_mcm"]),
                "source": r["source"],
            }
            for r in csv.DictReader(f)
        ]


# Presets are multipliers on each tank's own design inflow, so they stay valid if tanks.json changes.
PRESETS: dict[str, dict] = {
    "design": {
        "name": "Design inflow",
        "description": "Both pumps at their design rate with clear outlets.",
        "inflow_factor": 1.0, "outlet_factor": 1.0, "duration_sec": 1200,
    },
    "surge": {
        "name": "Inflow surge",
        "description": "Inflow raised to 2.2 times the design rate, outlets clear.",
        "inflow_factor": 2.2, "outlet_factor": 1.0, "duration_sec": 1200,
    },
    "blocked_outlet": {
        "name": "Blocked outlet",
        "description": "Design inflow with outlets passing 30 % of their calibrated discharge.",
        "inflow_factor": 1.0, "outlet_factor": 0.3, "duration_sec": 1200,
    },
    "surge_blocked": {
        "name": "Surge with blocked outlet",
        "description": "The two failures together: 2.2 times inflow and 30 % outlet discharge.",
        "inflow_factor": 2.2, "outlet_factor": 0.3, "duration_sec": 1200,
    },
    "recession": {
        "name": "Inflow stops",
        "description": "Pumps off. The tanks drain under gravity alone.",
        "inflow_factor": 0.0, "outlet_factor": 1.0, "duration_sec": 1200,
    },
    "michaung": {
        "name": "Cyclone Michaung rainfall",
        "description": "Pumps off; inflow follows the 144-hour December 2023 rainfall record, "
                       "one hour of rain every ten seconds.",
        "inflow_factor": 0.0, "outlet_factor": 1.0, "duration_sec": 1500, "rainfall": True,
    },
}
