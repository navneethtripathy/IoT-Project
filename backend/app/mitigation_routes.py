"""CivicTwin-R — REST routes for the Mitigation Studio (/api/mitigation/...)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(prefix="/api/mitigation", tags=["mitigation studio"])


class RunSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    event_id: str = Field(max_length=64)
    choice_id: Optional[str] = Field(None, max_length=64)
    values: Optional[dict[str, float]] = Field(None, description="Own parameter values instead of a choice")
    threshold_m: float = Field(0.15, ge=0.01, le=2.0)


@router.get("/options")
def options():
    """Events, the changes the model can represent, and the ones it cannot."""
    # The solver takes over a second to import, so it loads with the first request that needs it.
    from digital_twin import mitigation
    from digital_twin.terrain_hydrology import SCIENTIFIC_LIMITATIONS, terrain_engine

    return {
        "events": [mitigation.describe_event(e) for e in mitigation.EVENTS],
        "limits": {k: list(v) for k, v in mitigation.LIMITS.items()},
        "outside_the_model": mitigation.OUTSIDE_THE_MODEL,
        "limitations": SCIENTIFIC_LIMITATIONS,
        "domain": {"bounds_wgs84_quad": terrain_engine.bounds_wgs84_quad, "dx_m": terrain_engine.dx_m},
    }


@router.post("/run")
def run(spec: RunSpec):
    """Runs an event as it is, or an event with changes against the same event without them."""
    from backend.app.main import _remember_result  # main imports this module
    from digital_twin import mitigation
    from digital_twin.terrain_hydrology import terrain_engine

    try:
        cfg = mitigation.event_config(spec.event_id)
        values = spec.values
        if spec.choice_id is not None:
            choice = next((c for c in mitigation.choices_for(cfg) if c["id"] == spec.choice_id), None)
            if choice is None:
                raise ValueError(f"'{spec.choice_id}' does not apply to this event")
            values = choice["values"]
        base = terrain_engine.run_scenario(cfg)
        alt = base
        if values:
            changed = mitigation.modified_config(cfg, values)
            alt = terrain_engine.run_scenario(changed)
            _remember_result(changed.scenario_id, alt)
    except ValueError as err:
        raise HTTPException(422, str(err)) from err
    diff = terrain_engine.compare_scenarios(base, alt, include_exposure=True, threshold_m=spec.threshold_m)
    exposure = diff["infrastructure_exposure_comparison"]
    return {
        "event_id": spec.event_id,
        "choice_id": spec.choice_id,
        "values": values or {},
        "threshold_m": spec.threshold_m,
        "baseline": mitigation.digest(base, exposure["baseline"]),
        "result": mitigation.digest(alt, exposure["alternate"]),
        "causes": mitigation.causes(cfg, base),
        "explanation": mitigation.explain(base, alt) if values else [],
        "difference_png_data_url": diff["delta_raster_png_data_url"],
        "largest_drop_m": diff["max_local_decrease_m"],
        "largest_rise_m": diff["max_local_increase_m"],
        "places": diff["location_comparisons"],
        "provenance": "SIMULATED",
    }
