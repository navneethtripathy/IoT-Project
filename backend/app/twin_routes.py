"""CivicTwin-R — REST routes for the live two-tank twin (/api/twin/...)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.twin_service import TwinService

router = APIRouter(prefix="/api/twin", tags=["live twin"])


def _service(request: Request) -> TwinService:
    svc = getattr(request.app.state, "twin", None)
    if svc is None:
        raise HTTPException(503, "Twin service not initialized")
    return svc


def _checked(request: Request, tank_id: str) -> TwinService:
    svc = _service(request)
    if tank_id not in svc.tanks:
        raise HTTPException(404, f"Tank '{tank_id}' not found. Available: {list(svc.tanks)}")
    return svc


class RainfallSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    catchment_area_cm2: float = Field(300.0, gt=0, le=20000)
    runoff_coefficient: float = Field(0.8, ge=0, le=1)
    time_compression: float = Field(360.0, ge=1, le=36000)


class TankSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    initial_level_cm: Optional[float] = Field(None, ge=0, description="Omit to start from the live twin")
    reservoir: Optional[str] = Field(None, max_length=64, description="Start at this reservoir's storage percentage")
    inflow_cm3_s: Optional[float] = Field(None, ge=0, le=2000, description="Omit for the design inflow")
    outlet_factor: float = Field(1.0, ge=0, le=1, description="1 = calibrated outlet, 0 = blocked")
    rainfall: Optional[RainfallSpec] = None


class ScenarioSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    duration_sec: float = Field(1200.0, ge=10, le=6 * 3600)
    cascade_fraction: float = Field(0.0, ge=0, le=1)
    tanks: dict[str, TankSpec]


@router.get("/state")
def twin_state(request: Request):
    """Synchronised state of both tanks: measured, estimated, flows, water balance and diagnosis."""
    now = datetime.now(timezone.utc)
    return {"as_of": now.isoformat(), "tanks": _service(request).states(now)}


class ModeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["simulated", "physical"]


@router.put("/{tank_id}/mode")
def select_mode(request: Request, tank_id: str, spec: ModeSpec):
    """
    Chooses which feed a tank follows. Its estimate starts again, because the readings then describe a
    different tank. Nothing is switched on or off at either node.
    """
    return _checked(request, tank_id).modes.select(tank_id, spec.mode)


@router.get("/scenarios")
def scenario_options(request: Request):
    """Scenario presets with the rainfall and reservoir records that can drive them."""
    return _service(request).scenario_options()


@router.post("/scenario")
def run_scenario(request: Request, spec: ScenarioSpec):
    """Runs a scenario and a design-condition baseline from the same starting levels."""
    try:
        return _service(request).run_scenario(spec.model_dump())
    except ValueError as err:
        raise HTTPException(422, str(err)) from err


@router.get("/{tank_id}/history")
def twin_history(request: Request, tank_id: str, minutes: float = Query(15, ge=1, le=1440)):
    """Measured and estimated level over time. Points of kind gap_estimate had no reading behind them."""
    svc = _checked(request, tank_id)
    return {"tank_id": tank_id, "points": svc.manager.history(tank_id, minutes)}


@router.get("/{tank_id}/forecast")
def twin_forecast(
    request: Request,
    tank_id: str,
    horizon_sec: float = Query(600, ge=10, le=6 * 3600),
    inflow_cm3_s: Optional[float] = Query(None, ge=0, le=2000, allow_inf_nan=False),
):
    """Projects the current estimate forward with a 95 % band and threshold crossing times."""
    return _checked(request, tank_id).manager.forecast(tank_id, horizon_sec, inflow_cm3_s)


@router.get("/{tank_id}/gaps")
def twin_gaps(request: Request, tank_id: str):
    """Recovered outages, each scored against the first reading that arrived afterwards."""
    return _checked(request, tank_id).gaps(tank_id)


@router.get("/{tank_id}/estimates")
def twin_estimates(request: Request, tank_id: str, hours: float = Query(24, gt=0, le=24 * 31)):
    """Stored estimates that filled telemetry gaps, kept apart from the telemetry itself."""
    svc = _checked(request, tank_id)
    now = datetime.now(timezone.utc)
    rows = svc.store.estimates(tank_id, now - timedelta(hours=hours), now)
    return {"tank_id": tank_id, "provenance": "DIGITAL_TWIN", "count": len(rows), "estimates": rows}


@router.get("/{tank_id}/calibration")
def twin_calibration(request: Request, tank_id: str):
    return _checked(request, tank_id).calibration_info(tank_id)


@router.delete("/{tank_id}/calibration")
def reset_twin_calibration(request: Request, tank_id: str):
    """Returns the outlet coefficient to the design value. Past calibrations stay on record."""
    return _checked(request, tank_id).reset_calibration(tank_id)
