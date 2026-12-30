"""Commands to the simulated bench must all arrive, and the interface must know what was arranged."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import bench_routes
from backend.app.main import app
from scripts import mqtt_node_simulator as sim


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_bench_status_names_the_arranged_condition(client):
    client.post("/api/showcase/scenario/overflow")
    assert client.get("/api/showcase/status").json()["condition"] == "overflow"
    client.post("/api/showcase/node/node_01/sensor_fault")
    s = client.get("/api/showcase/status").json()
    assert s["active"] and s["faults"] == {"node_01": "sensor_fault"}
    client.post("/api/showcase/scenario/return_to_normal")
    s = client.get("/api/showcase/status").json()
    assert not s["active"] and s["since"] is None


@pytest.fixture
def control_file(tmp_path, monkeypatch):
    path = tmp_path / "control.json"
    monkeypatch.setattr(bench_routes, "SIMULATOR_CONTROL_FILE", path)
    monkeypatch.setattr(sim, "CONTROL_FILE", path)
    return path


EXTERNAL = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(simulator=None)))


def test_commands_sent_between_two_polls_are_all_applied(control_file):
    s = sim.MultiNodeMqttSimulator()
    bench_routes.trigger_showcase_scenario(EXTERNAL, "critical_inundation")
    bench_routes.control_showcase_node(EXTERNAL, "node_01", "sensor_fault")
    s.read_control_file()
    assert s.nodes["node_01"].sensor_fault
    for node in s.nodes.values():
        g = node.tank.geometry
        assert node.tank.current_level_cm == pytest.approx(0.87 * g.max_height_cm, abs=0.01)

    s.nodes["node_01"].tank.current_level_cm = 5.0
    s.read_control_file()
    assert s.nodes["node_01"].tank.current_level_cm == 5.0, "a command must be applied once"


def test_commands_from_an_earlier_run_do_not_apply(control_file):
    bench_routes.control_showcase_node(EXTERNAL, "node_01", "sensor_fault")
    s = sim.MultiNodeMqttSimulator()
    s.read_control_file()
    assert not s.nodes["node_01"].sensor_fault


@pytest.mark.parametrize("text", ["", "{", "[]", '{"nodes": {}}'])
def test_a_damaged_control_file_is_replaced(control_file, text):
    control_file.write_text(text)
    s = sim.MultiNodeMqttSimulator()
    bench_routes.control_showcase_node(EXTERNAL, "node_01", "sensor_fault")
    s.read_control_file()
    assert s.nodes["node_01"].sensor_fault
