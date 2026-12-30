# CivicTwin-R

[![CI](https://github.com/navneethtripathy/IoT-Project/actions/workflows/ci.yml/badge.svg)](https://github.com/navneethtripathy/IoT-Project/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A research platform for urban flooding, in two parts that never share data:

- **Tank twin.** Two bench tanks with ultrasonic level sensors, each paired with a virtual tank that follows it live. When a sensor or the network fails, the twin keeps estimating the level from the water balance and states how uncertain it is.
- **City model.** Chennai rainfall and reservoir records, and a shallow-water flood model over the terrain of south Chennai for comparing scenarios.

> No physical sensor has been connected yet. Every reading shown so far comes from the simulated nodes in this repository. See [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

| Section | What it answers |
| :--- | :--- |
| **Mission Control** | How are the tanks now, where are they heading, and does anything need attention? |
| **Digital Twin** | What does the twin know, how sure is it, and what if the inflow or outlet changed? |
| **Flood Intelligence** | Where does the flood model put water in south Chennai, and what stands in it? |
| **Mitigation Studio** | Why does water stand after a storm, and which change to the model leaves less of it? |
| **Emergency Preparedness** | Whom to call, what the authorities advise, and where the official warnings are. |

Each page has an Overview and an Engineering level. A tour and five demonstrations start from Mission Control; they drive the simulated tanks or the flood model, nothing is prerecorded.

![Mission Control](showcase/screenshots/00_mission_control.png)

| | |
| :---: | :---: |
| ![Live twin in three dimensions](showcase/screenshots/01_tank_twin.png)<br>The bench in 3D, drawn to scale from the live state | ![Mitigation Studio](showcase/screenshots/10_mitigation_studio.png)<br>Mitigation options run against the same storm |
| ![A sensor fault: the twin estimates through the gap](showcase/screenshots/02_sensor_fault.png)<br>Sensor fault, estimated through | ![What-if scenarios](showcase/screenshots/03_scenarios.png)<br>What-if scenarios from the live state |
| ![Validation](showcase/screenshots/04_validation.png)<br>Measured against estimated | ![Rainfall and reservoirs](showcase/screenshots/05_rainfall_and_reservoirs.png)<br>Historical rainfall and reservoirs |
| ![City map](showcase/screenshots/07_city_map.png)<br>Flood model on the city map | ![Scenario comparison](showcase/screenshots/08_scenario_comparison.png)<br>Two scenarios compared |
| ![Emergency Preparedness](showcase/screenshots/11_emergency.png)<br>Official numbers and guidance, with sources | ![System](showcase/screenshots/12_system.png)<br>The path of a reading, with the state of each part |

## Run it

Needs Python 3.11 or newer and [Mosquitto](https://mosquitto.org/download/). InfluxDB 2 and Node-RED are optional.

```bash
git clone https://github.com/navneethtripathy/IoT-Project.git
cd IoT-Project
./scripts/setup.sh
./scripts/showcase_start.sh
```

Or with Docker, everything included and two simulated nodes:

```bash
./scripts/setup.sh
docker compose --profile simulator up -d --build
```

| Address | What it is |
| :--- | :--- |
| <http://127.0.0.1:8000/> | Everything except the map |
| <http://127.0.0.1:8000/urban-twin> | City map |
| <http://127.0.0.1:8000/docs> | REST API reference |
| <http://127.0.0.1:1880/ui/> | Node-RED dashboard |

`./scripts/showcase_verify.sh` checks the running services and `./scripts/showcase_stop.sh` stops them. Configuration, real ESP32 nodes and troubleshooting are in [docs/SETUP.md](docs/SETUP.md).

## How the tank twin works

```text
ESP32 or simulated node ── MQTT ──► validation ──► SQLite (and InfluxDB)
                                        │
                                        ▼
                    extended Kalman filter around A dh/dt = Q_in − k√h
                                        │
              ┌─────────────┬───────────┴──────┬──────────────────┐
         level, inflow   unexplained      estimate through    forecast and
         and outflow     flow (leak or    an outage, then     what-if runs
         with a range    blockage)        gap recovery
```

Every value is marked as measured, estimated, recovered, forecast, simulated or historical, in the API and on screen. The equations are in [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

## Results

All of these use a simulated tank whose true level is known. They say how the methods compare, not how the physical bench will perform.

**Live twin** (`experiments/run_twin_validation.py`): 0.3 cm sensor noise, an outlet coefficient up to 8 % wrong, and inflow changes the twin is not told about. The sensor alone has a mean absolute error of 0.234 cm. The twin's is 0.095 cm with an inflow meter and 0.138 cm without, and its 95 % range contains the truth 98.1 % and 96.8 % of the time.

Error while readings are missing, in cm, with an inflow meter:

| Gap | Hold last value | Extend trend | **Twin, live** | Straight line* | **Twin, recovered*** |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 30 s | 0.372 | 1.058 | **0.129** | 0.173 | **0.128** |
| 60 s | 0.634 | 1.680 | **0.208** | 0.206 | **0.159** |
| 120 s | 1.106 | 2.191 | **0.430** | 0.294 | **0.246** |
| 300 s | 2.354 | 3.052 | **1.857** | 0.912 | **0.765** |

\* Uses the first reading after the gap, so it is only available afterwards.

Without an inflow meter the live advantage has almost gone by 300 s (2.296 cm against 2.354 cm for holding the last value).

**Open-loop model only** (`experiments/run_three_method_reconstruction.py`): noise-free readings, constant assumed inflow, no filter. Mean of three seeds, in cm:

| Gap | Hold last value | Extend trend | Straight line* | Model alone |
| ---: | ---: | ---: | ---: | ---: |
| 15 s | 0.231 | 0.053 | **0.030** | 0.202 |
| 30 s | 0.354 | 0.140 | **0.078** | 0.341 |
| 60 s | 0.543 | 0.409 | **0.249** | 0.606 |
| 120 s | 0.886 | 0.975 | **0.616** | 1.212 |

A mass balance that guesses its inflow does not beat simple methods. Estimating the unknown flow from the readings, as the live twin does, is what makes it useful. Earlier versions of this page showed seed 42 alone, where the model happened to do best at 15 s and 30 s.

## Layout

```text
backend/          FastAPI app, MQTT ingestion, storage, twin service, node simulator
  app/static/     Interface (plain ES modules, no build step, nothing loaded from other hosts)
digital_twin/     Tank model, live filter, scenarios, terrain flood model, mitigation, exposure, reports
  tanks.json      Tank geometry, calibration and sensor mounting: the one place to change it
experiments/      Reproducible benchmarks, written to results/
firmware/         ESP32 node and Wokwi circuit
mqtt/ nodered/    Broker configurations and dashboard flows
data/             Chennai rainfall, reservoir and map data and the emergency directory, with provenance
scripts/          Setup, start, stop, checks, data preparation
tests/            Unit, numerical, API, firmware logic and integration tests
reports/          Dated engineering reports, kept as written
```

## Test it

```bash
make lint
pytest --ignore=tests/test_influxdb.py --ignore=tests/test_live_showcase_integration.py tests/
```

CI runs these, compiles the firmware, starts the Docker stack, runs the integration tests against it and checks every screen in Chrome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## More

[Setup](docs/SETUP.md) · [Architecture](docs/ARCHITECTURE.md) · [Methodology](docs/METHODOLOGY.md) · [Data sources](docs/DATA_SOURCES.md) · [Limitations](docs/LIMITATIONS.md) · [Demonstration](showcase/DEMO_GUIDE.md) · [Technical report](docs/CivicTwin-R_Technical_Report.md) · [Firmware](firmware/esp32/README.md) · [Security](SECURITY.md)

Team #5, CivicTwin-R. [MIT License](LICENSE).
