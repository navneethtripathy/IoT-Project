"""
CivicTwin-R — Mitigation comparisons on the city flood model

Changes one assumption of a flood scenario at a time, runs the same solver again, and explains the
difference from the two water balances. Nothing here estimates: every figure is the difference between
two model runs, and what the model cannot represent is listed instead of approximated.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from typing import Any, Optional

from digital_twin.terrain_hydrology import PREDEFINED_SCENARIOS, HydroScenarioConfig, load_michaung_storm_window

# Presets that describe an event. The others are already variations of one of these.
EVENTS = ("heavy_rainfall", "extreme_rainfall", "michaung_replay", "reservoir_discharge")

MCM = 1e6
CUSEC = 0.0283168466

# kind "measure": something a city could do. kind "assumption": a condition nobody controls, or that
# only a dam operator does; shown so that the size of its effect is known.
CHOICES: list[dict[str, Any]] = [
    {
        "id": "drains_150", "kind": "measure", "name": "Drains carry half as much again",
        "change": {"drainage_efficiency_pct": ("scale", 1.5)},
        "why": "Rain that falls faster than drains and soil can take it stays on the surface. Raising the rate at "
               "which drains remove water shortens that surplus everywhere there are drains.",
        "limits": "The model removes water evenly from built-up land. It has no pipes, gradients or outfalls, so it "
                  "cannot say which drains to enlarge, and it assumes the drains have somewhere to discharge.",
    },
    {
        "id": "drains_200", "kind": "measure", "name": "Drains carry twice as much",
        "change": {"drainage_efficiency_pct": ("scale", 2.0)},
        "why": "More drainage shortens the time that rain outruns it. Compared with the smaller increase, this shows "
               "whether the benefit keeps growing.",
        "limits": "Doubling the rate is a test value, not a design. The model has no pipes, so it cannot say which "
                  "drains to enlarge, and it assumes they have somewhere to discharge.",
    },
    {
        "id": "soak_10", "kind": "measure", "name": "Ground soaks up 10 mm/h more",
        "change": {"infiltration_rate_mm_hr": ("add", 10.0)},
        "why": "Unpaved ground takes in water before it can run off. A higher rate stands for restored soil, parks "
               "and unpaved open land.",
        "limits": "It acts only on the unpaved share of each cell, and the soil never fills up in the model. After "
                  "days of rain real soil would take in much less.",
    },
    {
        "id": "drains_soak", "kind": "measure", "name": "Twice the drainage and 10 mm/h more soaking",
        "change": {"drainage_efficiency_pct": ("scale", 2.0), "infiltration_rate_mm_hr": ("add", 10.0)},
        "why": "Drains act on paved land and soil on unpaved land, so together they cover more of the city.",
        "limits": "The model has no pipes, gradients or outfalls, and its soil never fills up. Real drains and real soil "
                  "would both do less than this in a long storm.",
    },
    {
        "id": "drains_blocked", "kind": "assumption", "name": "Drains choked to a quarter",
        "change": {"drainage_efficiency_pct": ("scale", 0.25)},
        "why": "Shows what silt and rubbish cost: the drains exist but carry little.",
        "limits": "Every drain is choked equally. In reality blockages are local.",
    },
    {
        "id": "rain_less", "kind": "assumption", "name": "Rain one fifth lighter",
        "change": {"rainfall_intensity_mm_hr": ("scale", 0.8)},
        "why": "Shows how much of the result depends on the rainfall figure, which is the least certain input.",
        "limits": "Not something anyone can choose. The Michaung replay uses its recorded hours, so this is not offered there.",
    },
    {
        "id": "release_none", "kind": "assumption", "name": "No release from Chembarambakkam",
        "change": {"chembarambakkam_discharge_cusecs": ("set", 0.0)},
        "why": "Removes the water added upstream, leaving the rain alone.",
        "limits": "A research assumption, not advice on operating the reservoir. The model does not hold back the "
                  "water or check whether the reservoir could.",
    },
    {
        "id": "release_10000", "kind": "assumption", "name": "10,000 cusecs released from Chembarambakkam",
        "change": {"chembarambakkam_discharge_cusecs": ("set", 10000.0)},
        "why": "Adds water to the Adyar on top of the rain.",
        "limits": "A research assumption, not advice on operating the reservoir and not a forecast of a release.",
    },
]

OUTSIDE_THE_MODEL = [
    {"name": "Retention ponds and storage tanks",
     "reason": "The model has no storage elements. Deepening a lake or adding a tank would need its volume, inlet and outlet."},
    {"name": "Pumping stations", "reason": "There is no pipe network to pump from, and no pump schedule."},
    {"name": "Widening or desilting one canal", "reason": "Channels narrower than a 150 m cell are not resolved."},
    {"name": "Flood walls, bunds and raised roads", "reason": "They are far narrower than a cell and are not in the terrain."},
    {"name": "Tide gates and the state of the sea", "reason": "The coast is an open outlet; the tide does not hold water back."},
    {"name": "Cost, feasibility and time to build", "reason": "Nothing in the data supports such figures."},
]

LIMITS = {
    "drainage_efficiency_pct": (0.0, 250.0),
    "infiltration_rate_mm_hr": (0.0, 50.0),
    "rainfall_intensity_mm_hr": (0.0, 250.0),
    "chembarambakkam_discharge_cusecs": (0.0, 80000.0),
}


def event_config(event_id: str) -> HydroScenarioConfig:
    if event_id not in EVENTS:
        raise ValueError(f"unknown event '{event_id}'; available: {', '.join(EVENTS)}")
    return PREDEFINED_SCENARIOS[event_id]


def _is_replay(cfg: HydroScenarioConfig) -> bool:
    return cfg.mode == "historical_replay"


def choices_for(cfg: HydroScenarioConfig) -> list[dict[str, Any]]:
    """The choices that change something for this event, with the values they would use."""
    out = []
    for c in CHOICES:
        values = resolve(cfg, c["change"])
        if values and not (_is_replay(cfg) and "rainfall_intensity_mm_hr" in values):
            out.append({**{k: c[k] for k in ("id", "kind", "name", "why", "limits")}, "values": values})
    return out


def resolve(cfg: HydroScenarioConfig, change: dict[str, tuple[str, float]]) -> dict[str, float]:
    """Turns relative changes into parameter values, dropping any that would leave the event as it is."""
    values = {}
    for name, (how, amount) in change.items():
        current = getattr(cfg, name)
        new = {"scale": current * amount, "add": current + amount, "set": amount}[how]
        lo, hi = LIMITS[name]
        new = round(min(max(new, lo), hi), 3)
        if new != current:
            values[name] = new
    return values


def modified_config(cfg: HydroScenarioConfig, values: dict[str, float]) -> HydroScenarioConfig:
    for name, value in values.items():
        if name not in LIMITS:
            raise ValueError(f"'{name}' cannot be changed; allowed: {', '.join(LIMITS)}")
        lo, hi = LIMITS[name]
        if not lo <= value <= hi:
            raise ValueError(f"{name} must be between {lo:g} and {hi:g}")
    if _is_replay(cfg) and "rainfall_intensity_mm_hr" in values:
        raise ValueError("the replay uses its recorded rainfall; choose another event to change the rain")
    tag = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:8]
    return replace(
        cfg, scenario_id=f"mitigation_{cfg.scenario_id}_{tag}", scenario_name=f"{cfg.scenario_name}, changed",
        description="One or more assumptions changed in the Mitigation Studio.",
        provenance_tags=["user_defined_scenario", "mitigation_comparison"], **values,
    )


def flows(result: dict[str, Any]) -> dict[str, float]:
    """Where the water came from and went, in million cubic metres."""
    mb = result["summary"]["mass_balance"]
    return {
        "rain": mb["v_rain_m3"] / MCM, "upstream": mb["v_upstream_m3"] / MCM, "initial": mb["v_init_m3"] / MCM,
        "soaked_in": mb["v_infil_m3"] / MCM, "drained": mb["v_drain_m3"] / MCM,
        "flowed_out": mb["v_outflow_m3"] / MCM, "left_on_ground": mb["v_final_m3"] / MCM,
    }


def rain_profile(cfg: HydroScenarioConfig) -> dict[str, float]:
    if _is_replay(cfg):
        hours, _, meta = load_michaung_storm_window(hours=int(round(cfg.duration_hours)))
        return {"mean_mm_h": sum(hours) / len(hours), "peak_mm_h": meta["peak_hourly_mm"],
                "total_mm": meta["window_cumulative_mm"]}
    return {"mean_mm_h": cfg.rainfall_intensity_mm_hr, "peak_mm_h": cfg.rainfall_intensity_mm_hr,
            "total_mm": cfg.rainfall_intensity_mm_hr * cfg.duration_hours}


def causes(cfg: HydroScenarioConfig, result: dict[str, Any]) -> list[str]:
    """Why water is standing in this run, read from its inputs and water balance."""
    f = flows(result)
    rain = rain_profile(cfg)
    drains = cfg.nominal_drain_cap_mm_hr * cfg.drainage_efficiency_pct / 100.0
    supply = f["rain"] + f["upstream"] + f["initial"]
    if supply <= 0:
        return ["No water enters the model in this event."]
    out = []
    peak = rain["peak_mm_h"]
    if peak > drains:
        out.append(f"Rain reaches {peak:.0f} mm/h, while the drains in the model take at most {drains:.0f} mm/h from built-up "
                   "land. The rest has to soak in, run off or stay.")
    else:
        out.append(f"The drains in the model could take {drains:.0f} mm/h, more than the {peak:.0f} mm/h of rain at its peak, "
                   "so water stands mainly where runoff collects.")
    if f["upstream"] > 0:
        m3s = cfg.chembarambakkam_discharge_cusecs * CUSEC
        out.append(f"{f['upstream']:.1f} million m³ enters from upstream at {m3s:.0f} m³/s, "
                   f"{100 * f['upstream'] / supply:.0f} % of all the water in this run.")
    out.append(f"Of {supply:.1f} million m³ in total, {f['drained']:.1f} drained, {f['soaked_in']:.1f} soaked in and "
               f"{f['flowed_out']:.1f} reached the sea or the edge of the model. {f['left_on_ground']:.1f} was still on the ground "
               "at the end, in lakes and marshes as well as streets.")
    return out


def explain(base: dict[str, Any], alt: dict[str, Any]) -> list[str]:
    """What moved between two runs, from their water balances."""
    b, a = flows(base), flows(alt)
    names = {"rain": "fell as rain", "upstream": "came from upstream", "drained": "went down the drains",
             "soaked_in": "soaked into the ground", "flowed_out": "flowed out of the area",
             "left_on_ground": "was left on the ground"}
    moved = sorted(((a[k] - b[k], k) for k in names), key=lambda x: -abs(x[0]))
    out = [f"{abs(d):.2f} million m³ {'more' if d > 0 else 'less'} {names[k]}." for d, k in moved if abs(d) >= 0.005]
    return out or ["The two runs are the same to within 0.005 million m³."]


def digest(result: dict[str, Any], exposure: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    s = result["summary"]
    out = {
        "scenario_id": result["scenario"]["id"],
        "flooded_area_km2": s["urban_inundated_area_km2"],
        "standing_water_mcm": s["stored_water_volume_mcm"],
        "mean_depth_m": s["mean_flooded_urban_depth_m"],
        "peak_depth_m": s["max_urban_depth_m"],
        "mass_balance_error_m3": s["mass_balance"]["residual_m3"],
        "flows_mcm": {k: round(v, 4) for k, v in flows(result).items()},
        "raster_png_data_url": result["raster_png_data_url"],
    }
    if exposure:
        out.update(buildings=exposure["exposed_buildings_count"], roads_km=exposure["exposed_roads_km"],
                   facilities=exposure["critical_facilities_exposed"])
    return out


def describe_event(event_id: str) -> dict[str, Any]:
    cfg = event_config(event_id)
    keep = ("scenario_name", "description", "mode", "duration_hours", "infiltration_rate_mm_hr",
            "drainage_efficiency_pct", "nominal_drain_cap_mm_hr", "chembarambakkam_discharge_cusecs",
            "rainfall_intensity_mm_hr")
    d = asdict(cfg)
    return {"id": event_id, **{k: d[k] for k in keep}, "rain": {k: round(v, 1) for k, v in rain_profile(cfg).items()},
            "choices": choices_for(cfg)}
