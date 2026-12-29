"""Mitigation Studio: every figure must be the difference between two runs of the flood model."""

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from digital_twin import mitigation
from digital_twin.terrain_hydrology import PREDEFINED_SCENARIOS


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def run(client, **body):
    r = client.post("/api/mitigation/run", json={"event_id": "heavy_rainfall", **body})
    assert r.status_code == 200, r.text
    return r.json()


def test_options_offer_only_what_changes_the_event(client):
    events = {e["id"]: e for e in client.get("/api/mitigation/options").json()["events"]}
    assert "rain_less" in [c["id"] for c in events["heavy_rainfall"]["choices"]]
    assert "rain_less" not in [c["id"] for c in events["michaung_replay"]["choices"]], "recorded rain is fixed"
    assert "release_none" not in [c["id"] for c in events["heavy_rainfall"]["choices"]], "nothing to remove"
    assert "release_none" in [c["id"] for c in events["reservoir_discharge"]["choices"]]


def test_figures_match_the_flood_model_and_the_exposure_api(client):
    r = run(client, choice_id="drains_200")
    direct = client.post("/api/urban/scenario", json={
        "scenario_id": "check", "rainfall_intensity_mm_hr": 45, "duration_hours": 4,
        "infiltration_rate_mm_hr": 5, "drainage_efficiency_pct": 200}).json()["summary"]
    assert r["result"]["flooded_area_km2"] == direct["urban_inundated_area_km2"]
    assert r["result"]["standing_water_mcm"] == direct["stored_water_volume_mcm"]
    assert r["result"]["mean_depth_m"] == direct["mean_flooded_urban_depth_m"]
    exposed = client.get("/api/urban/exposure", params={
        "scenario_id": r["result"]["scenario_id"], "threshold_m": 0.15, "include_geojson": False}).json()
    assert r["result"]["buildings"] == exposed["buildings"]["exposed_count"]


def test_directions_are_physical(client):
    better, worse = run(client, choice_id="drains_200"), run(client, choice_id="drains_blocked")
    assert better["result"]["flooded_area_km2"] < better["baseline"]["flooded_area_km2"]
    assert worse["result"]["flooded_area_km2"] > worse["baseline"]["flooded_area_km2"]
    assert better["result"]["flows_mcm"]["drained"] > better["baseline"]["flows_mcm"]["drained"]
    assert "more went down the drains" in " ".join(better["explanation"])


@pytest.mark.parametrize("choice", ["drains_200", "soak_10"])
def test_water_is_accounted_for(client, choice):
    f = run(client, choice_id=choice)["result"]["flows_mcm"]
    supply = f["rain"] + f["upstream"] + f["initial"]
    assert supply == pytest.approx(f["soaked_in"] + f["drained"] + f["flowed_out"] + f["left_on_ground"], rel=2e-3)


def test_an_event_without_changes_is_its_own_baseline(client):
    r = run(client)
    assert r["result"] == r["baseline"] and r["explanation"] == []


@pytest.mark.parametrize("body", [
    {"event_id": "nowhere"}, {"choice_id": "retention_pond"}, {"values": {"mannings_n": 0.1}},
    {"values": {"drainage_efficiency_pct": 900}}, {"event_id": "michaung_replay", "values": {"rainfall_intensity_mm_hr": 10}},
])
def test_unsupported_requests_are_refused(client, body):
    assert client.post("/api/mitigation/run", json={"event_id": "heavy_rainfall", **body}).status_code == 422


def test_each_choice_changes_one_thing_unless_it_says_so():
    cfg = PREDEFINED_SCENARIOS["heavy_rainfall"]
    for c in mitigation.choices_for(cfg):
        assert len(c["values"]) == (2 if c["id"] == "drains_soak" else 1), c["id"]
        assert c["why"] and c["limits"]


def test_bench_status_names_the_arranged_condition(client):
    client.post("/api/showcase/scenario/overflow")
    assert client.get("/api/showcase/status").json()["condition"] == "overflow"
    client.post("/api/showcase/node/node_01/sensor_fault")
    s = client.get("/api/showcase/status").json()
    assert s["active"] and s["faults"] == {"node_01": "sensor_fault"}
    client.post("/api/showcase/scenario/return_to_normal")
    s = client.get("/api/showcase/status").json()
    assert not s["active"] and s["since"] is None
