"""
CivicTwin-R — Twin service

Connects the live twins to ingestion, storage and persistence, and runs scenarios from the current
state of the tanks.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

from backend.operating_mode import NOT_IN_USE, OperatingModes, feed_kind
from backend.storage import StorageBackend
from backend.twin_store import TwinStore
from digital_twin import tank_scenarios as ts
from digital_twin.live_twin import LiveTwinManager, SyncState
from digital_twin.tank_twin import (
    PhysicalTankModel,
    TankCalibrationResult,
    calibrate_drain_down,
    load_tank_definitions,
)

logger = logging.getLogger("civictwin.twin_service")

RESTORE_WINDOW = timedelta(minutes=60)
RESTORE_MAX_ROWS = 2000
# A drain-down that does not follow Torricelli's law is a bad experiment, not a new coefficient.
MIN_CALIBRATION_R2 = 0.95


class TwinService:
    def __init__(self, tanks: dict[str, PhysicalTankModel], storage: StorageBackend, store: TwinStore):
        self.tanks = tanks
        self.storage = storage
        self.store = store
        self._design_k = {d["tank_id"]: d["drainage_k"] for d in load_tank_definitions()}
        self.manager = LiveTwinManager(tanks, on_points=store.save_points)
        self.modes = OperatingModes({t.geometry.node_id: tank_id for tank_id, t in tanks.items()},
                                    store.load_mode, store.save_mode)
        self.modes.on_change(lambda tank_id, _mode: self.manager.restart(tank_id))

    def start(self, now: Optional[datetime] = None) -> None:
        """Load saved calibrations, then replay recent telemetry so a restart resumes where it left off."""
        now = now or datetime.now(timezone.utc)
        for tank_id, tank in self.tanks.items():
            saved = self.store.active_calibration(tank_id)
            self.manager.set_drainage_k(tank_id, saved["drainage_k"] if saved else self._design_k[tank_id])
            rows = self.storage.query_latest(tank.geometry.node_id, limit=RESTORE_MAX_ROWS)
            cutoff = (now - RESTORE_WINDOW).isoformat()
            mode = self.modes.mode(tank_id)
            recent = [r for r in reversed(rows)
                      if (r.get("event_timestamp") or "") >= cutoff
                      and NOT_IN_USE not in (r.get("quality_flags") or "")
                      and mode in (None, feed_kind(r.get("source")))]
            n = self.manager.restore(tank_id, recent)
            logger.info("Twin %s restored from %d stored readings", tank_id, n)

    def close(self) -> None:
        self.store.close()

    def on_record(self, record) -> None:
        if NOT_IN_USE not in record.quality_flags:
            self.manager.ingest(record)

    # ── state ────────────────────────────────────────────────────────────

    def states(self, now: datetime) -> list[dict]:
        return [{**s, "operating_mode": self.modes.describe(s["tank_id"])} for s in self.manager.states(now)]

    # ── calibration ──────────────────────────────────────────────────────

    def calibrate(self, tank_id: str, times: list[float], levels: list[float],
                  area_cm2: Optional[float], apply: bool) -> dict:
        if len(times) != len(levels):
            raise ValueError(f"times_sec has {len(times)} values but levels_cm has {len(levels)}")
        tank = self.tanks[tank_id]
        previous_k = tank.drainage_k
        result: TankCalibrationResult = calibrate_drain_down(
            samples=list(zip(times, levels, strict=True)),
            area_cm2=area_cm2 if area_cm2 is not None else tank.geometry.area_cm2,
            tank_id=tank_id,
        )
        good = result.status == "success" and result.calibrated_k > 0 and result.r_squared >= MIN_CALIBRATION_R2
        area_matches = area_cm2 is None or math.isclose(area_cm2, tank.geometry.area_cm2, rel_tol=0.01)
        applied = bool(apply and good and area_matches)
        if applied:
            self.manager.set_drainage_k(tank_id, result.calibrated_k)
            self.store.save_calibration(tank_id, result.calibrated_k, result.r_squared, result.rmse_cm,
                                        result.num_samples)
            logger.info("Tank %s k %.4f -> %.4f (R^2=%.4f)", tank_id, previous_k, result.calibrated_k,
                        result.r_squared)
        reason = None
        if not good:
            reason = f"fit not accepted: status={result.status}, R²={result.r_squared:.3f} (needs {MIN_CALIBRATION_R2})"
        elif apply and not area_matches:
            reason = "the area differs from this tank's configured area, so the coefficient does not apply to it"
        return {**result.to_dict(), "previous_k": previous_k, "applied": applied, "rejected_reason": reason}

    def reset_calibration(self, tank_id: str) -> dict:
        self.store.clear_active_calibration(tank_id)
        self.manager.set_drainage_k(tank_id, self._design_k[tank_id])
        return self.calibration_info(tank_id)

    def calibration_info(self, tank_id: str) -> dict:
        return {
            "tank_id": tank_id,
            "active_k": round(self.tanks[tank_id].drainage_k, 4),
            "design_k": self._design_k[tank_id],
            "is_calibrated": self.store.active_calibration(tank_id) is not None,
            "history": self.store.calibrations(tank_id),
        }

    # ── recovery ─────────────────────────────────────────────────────────

    def gaps(self, tank_id: str) -> dict:
        gaps = self.manager.gaps(tank_id)
        errors = [abs(g["terminal_error_cm"]) for g in gaps]
        return {
            "tank_id": tank_id,
            "gaps": gaps[::-1],
            "mean_abs_terminal_error_cm": round(sum(errors) / len(errors), 3) if errors else None,
        }

    # ── scenarios ────────────────────────────────────────────────────────

    def scenario_options(self) -> dict:
        rain = ts.load_hourly_rainfall()
        defaults = ts.RainfallForcing()
        return {
            "presets": [{"id": pid, **p} for pid, p in ts.PRESETS.items()],
            "rainfall": rain,
            "rainfall_defaults": {
                "catchment_area_cm2": defaults.catchment_area_cm2,
                "runoff_coefficient": defaults.runoff_coefficient,
                "time_compression": defaults.time_compression,
            },
            "reservoirs": ts.load_reservoirs(),
            "limits": {"max_duration_sec": ts.MAX_DURATION_SEC},
        }

    def _initial_level(self, tank_id: str, spec: dict) -> tuple[float, str]:
        tank = self.tanks[tank_id]
        if spec.get("initial_level_cm") is not None:
            return float(spec["initial_level_cm"]), "specified"
        if spec.get("reservoir"):
            match = next((r for r in ts.load_reservoirs() if r["name"] == spec["reservoir"]), None)
            if match is None:
                raise ValueError(f"unknown reservoir '{spec['reservoir']}'")
            return match["fill_pct"] / 100.0 * tank.geometry.max_height_cm, f"{match['name']} storage percentage"
        state = self.manager.state(tank_id)
        if state["sync_state"] in (SyncState.SYNCED.value, SyncState.ESTIMATING.value):
            return state["estimated_level_cm"], "live twin"
        design = next(d for d in load_tank_definitions() if d["tank_id"] == tank_id)
        return design["initial_level_cm"], "design initial level (twin not synchronised)"

    def run_scenario(self, spec: dict) -> dict:
        """
        Runs the requested conditions and a baseline that shares the same starting levels, with
        design inflow and clear outlets, so differences come from the scenario alone.
        """
        cascade = float(spec.get("cascade_fraction") or 0.0)
        rain = ts.load_hourly_rainfall() if any(t.get("rainfall") for t in spec["tanks"].values()) else None
        hourly = rain["hourly_mm"] if rain else []
        cases, base_cases, origins = {}, {}, {}
        for tank_id in self.tanks:
            t = spec["tanks"].get(tank_id)
            if t is None:
                continue
            level, origins[tank_id] = self._initial_level(tank_id, t)
            design_q = self.tanks[tank_id].default_q_in
            inflow = t.get("inflow_cm3_s")
            cases[tank_id] = ts.TankCase(
                initial_level_cm=level,
                inflow_cm3_s=design_q if inflow is None else float(inflow),
                outlet_factor=float(t.get("outlet_factor", 1.0)),
                rainfall=ts.RainfallForcing(**t["rainfall"]) if t.get("rainfall") else None,
            )
            base_cases[tank_id] = ts.TankCase(initial_level_cm=level, inflow_cm3_s=design_q)
        if unknown := set(spec["tanks"]) - set(self.tanks):
            raise ValueError(f"unknown tank(s): {', '.join(sorted(unknown))}")
        if not cases:
            raise ValueError("at least one tank is required")

        duration = float(spec["duration_sec"])
        scenario = ts.simulate(self.tanks, ts.ScenarioRun(duration, cases, cascade, hourly_rain_mm=hourly))
        baseline = ts.simulate(self.tanks, ts.ScenarioRun(duration, base_cases, cascade))
        return {
            "scenario": scenario,
            "baseline": baseline,
            "difference": ts.compare(baseline, scenario),
            "initial_level_origin": origins,
            "rainfall_source": {k: rain[k] for k in ("event", "source", "total_mm", "peak_mm_h")} if rain else None,
            "provenance": "SIMULATED",
            "note": "Model output. Not a measurement and not a forecast for any real catchment.",
        }
