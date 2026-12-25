"""
CivicTwin-R — Live twin validation under realistic error

run_three_method_reconstruction.py compares estimators on a noise-free series produced by the same
model it tests. This experiment removes that advantage. The reference tank

    * has an outlet coefficient up to 8 % away from the one the twin believes,
    * is fed by an inflow with a slow swing and random steps the twin does not know in advance,
    * is measured with 0.3 cm (1 sigma) sensor noise,
    * is integrated with Heun's method at 0.1 s, not with the twin's RK4,

and outages are placed at many random positions. During an outage neither level nor inflow reaches
the twin. Errors are taken against the true level, not against noisy readings.

The reference is still simulated. These figures say how the estimator behaves under stated errors;
they are not evidence about physical hardware.

Usage:
    python -m experiments.run_twin_validation
"""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config
from digital_twin.live_twin import TankTwin
from digital_twin.reconstruction import linear_interpolation, linear_trend_causal, locf
from digital_twin.tank_twin import create_default_tanks

DT = 5.0
DURATION_SEC = 5400.0
SEEDS = [11, 23, 37, 41, 59, 67]
K_ERRORS = [-0.08, 0.0, 0.08]
GAPS_SEC = [30, 60, 120, 300]
WARMUP_STEPS = 80
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
OUTPUT = config.TABLES_DIR / "twin_validation.json"
METHODS = ["locf", "causal_trend", "twin_online", "linear_interpolation", "twin_bridged"]


def reference_run(tank_id: str, k_error: float, seed: int) -> tuple[list[float], list[float], list[float]]:
    """Returns (true level, noisy level, mean inflow over the preceding interval), one per DT."""
    tank = create_default_tanks()[tank_id]
    rng = random.Random(f"{tank_id}-{k_error}-{seed}")
    k = tank.drainage_k * (1 + k_error)
    area, h_max = tank.geometry.area_cm2, tank.geometry.max_height_cm
    h, step_level, h_dt = tank.current_level_cm, 1.0, 0.1
    period, phase = rng.uniform(400, 900), rng.uniform(0, 2 * math.pi)
    truth, noisy, inflow = [], [], []
    for i in range(int(DURATION_SEC / DT)):
        if rng.random() < DT / 400:  # a pump change about every 400 s
            step_level = rng.uniform(0.6, 1.5)
        q_sum = 0.0
        for j in range(round(DT / h_dt)):
            t = i * DT + j * h_dt
            q = tank.default_q_in * step_level * (1 + 0.25 * math.sin(2 * math.pi * t / period + phase))
            f1 = (q - k * math.sqrt(max(h, 0))) / area
            f2 = (q - k * math.sqrt(max(h + h_dt * f1, 0))) / area
            h = min(max(h + 0.5 * h_dt * (f1 + f2), 0.0), h_max)
            q_sum += q
        truth.append(h)
        noisy.append(min(max(h + rng.gauss(0, tank.geometry.sensor_noise_std_cm), 0.0), h_max))
        inflow.append(q_sum / round(DT / h_dt))
    return truth, noisy, inflow


def place_gaps(n: int, gap_steps: int, seed: int) -> list[int]:
    """Start indices of outages, at least 60 intervals of data before each one."""
    rng = random.Random(seed * 1000 + gap_steps)
    starts, i = [], WARMUP_STEPS
    while i + gap_steps + 2 < n:
        starts.append(i + rng.randint(0, 20))
        i = starts[-1] + gap_steps + 60
    return [s for s in starts if s + gap_steps + 1 < n]


def run_twin(tank_id: str, noisy: list[float], inflow: list[float], missing: set[int], metered: bool) -> TankTwin:
    twin = TankTwin(create_default_tanks()[tank_id], history_size=100_000)
    for i, z in enumerate(noisy):
        if i not in missing:
            twin.update(T0 + timedelta(seconds=DT * i), z, inflow[i] if metered else None, "PYTHON_SIMULATED")
    return twin


def stats(errors: list[float]) -> dict:
    return {
        "mae_cm": round(statistics.fmean(errors), 3),
        "rmse_cm": round(math.sqrt(statistics.fmean([e * e for e in errors])), 3),
        "max_error_cm": round(max(errors), 3),
        "points": len(errors),
    }


def gap_errors(tank_id: str, k_error: float, seed: int, gap_sec: int, metered: bool) -> dict[str, list[float]]:
    truth, noisy, inflow = reference_run(tank_id, k_error, seed)
    steps = round(gap_sec / DT)
    starts = place_gaps(len(truth), steps, seed)
    missing = {i for s in starts for i in range(s, s + steps)}
    masked = [None if i in missing else z for i, z in enumerate(noisy)]
    twin = run_twin(tank_id, noisy, inflow, missing, metered)
    by_time = {p["t"]: p for p in twin.history if p["kind"] == "gap_estimate"}
    series = {"locf": locf(masked), "causal_trend": linear_trend_causal(masked),
              "linear_interpolation": linear_interpolation(masked)}
    out: dict[str, list[float]] = {m: [] for m in METHODS}
    for i in sorted(missing):
        for name, values in series.items():
            out[name].append(abs(values[i] - truth[i]))
        p = by_time[(T0 + timedelta(seconds=DT * i)).isoformat()]
        out["twin_online"].append(abs(p["estimated_cm"] - truth[i]))
        out["twin_bridged"].append(abs(p["bridged_cm"] - truth[i]))
    return out


def tracking_errors(metered: bool) -> dict:
    raw, est, covered = [], [], 0
    for tank_id in create_default_tanks():
        for k_error in K_ERRORS:
            for seed in SEEDS:
                truth, noisy, inflow = reference_run(tank_id, k_error, seed)
                points = list(run_twin(tank_id, noisy, inflow, set(), metered).history)
                for i in range(WARMUP_STEPS, len(truth)):
                    raw.append(abs(noisy[i] - truth[i]))
                    est.append(abs(points[i]["estimated_cm"] - truth[i]))
                    covered += est[-1] <= 1.96 * points[i]["sigma_cm"]
    return {"raw_sensor": stats(raw), "twin": stats(est), "interval_95_coverage_pct": round(100 * covered / len(est), 1)}


def main() -> dict:
    rows = []
    for metered in (True, False):
        for gap_sec in GAPS_SEC:
            pooled: dict[str, list[float]] = {m: [] for m in METHODS}
            for tank_id in create_default_tanks():
                for k_error in K_ERRORS:
                    for seed in SEEDS:
                        for m, e in gap_errors(tank_id, k_error, seed, gap_sec, metered).items():
                            pooled[m] += e
            rows.append({
                "gap_sec": gap_sec,
                "inflow": "metered" if metered else "not metered",
                "methods": {m: stats(e) for m, e in pooled.items()},
            })
    result = {
        "experiment": "Live twin validation with noise, outlet mismatch and unknown inflow changes",
        "data_source": "SIMULATED VALIDATION",
        "reference": {"duration_sec": DURATION_SEC, "sample_interval_sec": DT, "seeds": SEEDS,
                      "outlet_coefficient_errors": K_ERRORS, "sensor_noise_std_cm": 0.3},
        "information": {
            "online": "locf, causal_trend and twin_online use only readings before the outage",
            "retrospective": "linear_interpolation and twin_bridged also use the first reading after it",
        },
        "tracking": {"metered": tracking_errors(True), "not_metered": tracking_errors(False)},
        "gap_reconstruction": rows,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    res = main()
    for name, t in res["tracking"].items():
        print(f"tracking, {name}: sensor MAE {t['raw_sensor']['mae_cm']}  twin MAE {t['twin']['mae_cm']}  "
              f"95% interval covers {t['interval_95_coverage_pct']}%")
    print(f"\n{'inflow':<12}{'gap':>6}" + "".join(f"{m:>22}" for m in METHODS))
    for r in res["gap_reconstruction"]:
        print(f"{r['inflow']:<12}{r['gap_sec']:>5}s" + "".join(f"{r['methods'][m]['mae_cm']:>22}" for m in METHODS))
