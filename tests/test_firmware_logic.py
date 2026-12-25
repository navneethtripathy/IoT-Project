"""
Firmware logic compiled for the host and checked against the Python side of the system.

This exercises node_logic.h and node_config.h. It does not run on an ESP32: pin timing, WiFi and the
real probe need the hardware checks listed in firmware/esp32/README.md.
"""

import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.node_simulator import OFFLINE_BUFFER_SIZE
from digital_twin.edge_warning import EdgeWarningEvaluator
from digital_twin.tank_twin import create_default_tanks

FIRMWARE = Path(__file__).resolve().parent.parent / "firmware" / "esp32"
CXX = shutil.which("g++") or shutil.which("clang++")
pytestmark = pytest.mark.skipif(CXX is None, reason="no C++ compiler on this machine")


def build(out_dir: Path, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [CXX, "-std=c++17", "-Wall", "-Wextra", "-Werror", *flags,
         str(FIRMWARE / "test_host" / "logic_host.cpp"), "-o", str(out_dir / "logic")],
        capture_output=True, text=True, timeout=60,
    )


def ask(binary: Path, commands: list[str]) -> list[str]:
    done = subprocess.run([str(binary)], input="\n".join(commands), capture_output=True, text=True,
                          timeout=10, check=True)
    return done.stdout.splitlines()


@pytest.fixture(scope="module")
def node1(tmp_path_factory):
    d = tmp_path_factory.mktemp("node1")
    r = build(d, "-DNODE_SELECT=1")
    assert r.returncode == 0, r.stderr
    return d / "logic"


@pytest.mark.parametrize("select,tank_id", [(1, "tank_01"), (2, "tank_02")])
def test_geometry_matches_the_twin(tmp_path, select, tank_id):
    r = build(tmp_path, f"-DNODE_SELECT={select}")
    assert r.returncode == 0, r.stderr
    node, zone, height, mount, lo, hi, buf = ask(tmp_path / "logic", ["config"])[0].split()
    g = create_default_tanks()[tank_id].geometry
    assert (node, zone) == (g.node_id, g.zone_id)
    assert [float(height), float(mount), float(lo), float(hi)] == [
        g.max_height_cm, g.sensor_mount_height_cm, g.sensor_min_range_cm, g.sensor_max_range_cm]
    assert int(buf) == OFFLINE_BUFFER_SIZE


def test_mounting_inside_the_blind_zone_does_not_compile(tmp_path):
    r = build(tmp_path, "-DNODE_SELECT=1", "-DMOUNT_HEIGHT_CM=60.0f")
    assert r.returncode != 0 and "blind zone" in r.stderr


def test_alarm_agrees_with_python_evaluator(node1):
    rng, ev = random.Random(5), EdgeWarningEvaluator()
    level, cmds, expected = 60.0, [], []
    for _ in range(5000):
        level = min(100.0, max(0.0, level + rng.gauss(0, 3)))
        valid = rng.random() > 0.25
        pct = round(level, 2)
        cmds.append(f"alert {int(valid)} {pct}")
        expected.append(ev.evaluate(pct if valid else None, valid)[0].value)
    got = ask(node1, cmds)
    assert got == expected
    assert set(got) == {"normal", "warning", "critical", "fault"}


def test_full_range_is_measurable(node1):
    g = create_default_tanks()["tank_01"].geometry
    rows = ask(node1, [f"level {g.distance_from_level(h)}" for h in (0, 35, 42.5, 50)])
    assert [r.split()[0] for r in rows] == ["1"] * 4
    assert [float(r.split()[2]) for r in rows] == pytest.approx([0, 70, 85, 100], abs=0.01)


def test_bad_echo_is_a_fault_not_a_level(node1):
    # inside the blind zone, no echo, below the floor, beyond range
    assert [r.split()[0] for r in ask(node1, ["level 10", "level -1", "level 90", "level 500"])] == ["0"] * 4


def test_median_and_sound_speed(node1):
    med, none, warm, cool, lost = ask(
        node1, ["median 5 30 31 95 29 30.5", "median 0", "echo 4000 32", "echo 4000 20", "echo 0 20"])
    assert float(med) == pytest.approx(30.5) and float(none) == -1
    assert float(warm) / float(cool) == pytest.approx((331.3 + 0.606 * 32) / (331.3 + 0.606 * 20), rel=1e-4)
    assert float(lost) == -1


def test_buffer_keeps_the_newest_readings(node1):
    out = ask(node1, [f"push {i}" for i in range(1, 7)] + ["pop"])
    assert out[3] == "4 1 0" and out[5] == "4 3 2" and out[6] == "3"


def test_reading_time_survives_millis_wrap(node1):
    assert ask(node1, ["epoch 1700000100 60000 30000", f"epoch 1700000100 5000 {2**32 - 5000}"]) == [
        "1700000070", "1700000090"]


def test_no_credentials_in_firmware_sources():
    text = (FIRMWARE / "src" / "main.ino").read_text()
    assert re.search(r'#define WIFI_PASSWORD ""', text)
    assert not (FIRMWARE / "src" / "secrets.h").exists() or subprocess.run(
        ["git", "check-ignore", "-q", str(FIRMWARE / "src" / "secrets.h")], cwd=FIRMWARE).returncode == 0
