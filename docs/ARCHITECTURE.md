# System Architecture

CivicTwin-R implements two cleanly separated cyber-physical workstreams within a unified offline-capable web platform:

1. **Chennai 3D Urban Flood Digital Twin (Primary Workstream A)** — Geospatial MapLibre GL JS WebGL interface (`EPSG:4326`) coupled with `Landlab OverlandFlow` 2D shallow-water routing on a metric `EPSG:32644` (UTM Zone 44N, `150 m`) grid derived from Copernicus GLO-30 topography, official Tamil Nadu CFM-DSS WFS layers, and OpenStreetMap extracts.
2. **Tank twin (Workstream B)** — two bench nodes (`node_01`, `node_02`), at present simulated, that publish ultrasonic level readings over MQTT. The backend validates and stores them and keeps one live twin per tank.

---

## Multi-Tier Data Flow

```text
Workstream A — Urban Flood Terrain Twin
  Copernicus GLO-30 DEM + CFM-DSS WFS + OSM PBF
        |
        v (EPSG:32644 UTM 44N, dx=150m, 111x175 cells)
  digital_twin/terrain_hydrology.py (Landlab OverlandFlow + Terrarium 3D DEM + Sensitivity)
        |
        +--> digital_twin/exposure_engine.py (EPSG:32644 buildings, deduplicated roads, watersheds/wards)
        +--> digital_twin/report_generator.py (Offline A4 ReportLab + Matplotlib PDF & CSV reports)
        |
        v (GeoJSON + RGBA/Delta PNG + Terrarium tiles + exposure/neighbourhood summaries)
  FastAPI REST (/api/urban/*) -> Offline MapLibre 3D UI (/urban-twin) & Flood model view (/#flood)

Workstream B — Tank twin
  ESP32 or scripts/mqtt_node_simulator.py
        |
        v
  Mosquitto (1883) ------------------> Node-RED (/ui/)
        |
        v
  backend/ingestion.py        schema, range and duplicate checks, freshness, alarms
        |
        +--> backend/storage.py         SQLite, main store
        +--> backend/storage_influx.py  InfluxDB, optional copy
        +--> backend/twin_service.py    one live twin per tank (digital_twin/live_twin.py)
                 |
                 +--> backend/twin_store.py   twin state, gaps and recovered values
                 +--> /api/twin/*             state, forecast, scenarios, calibration
```

---

## MQTT Topic & Payload Contract

Prefix: `civictwin/v1/`. The simulator publishes at QoS 1. The ESP32 publishes at QoS 0, a limit of its MQTT library, and keeps ten minutes of readings in memory to resend after an outage.

| Topic Pattern | Retain | Cadence | Purpose |
| :--- | :--- | :--- | :--- |
| `civictwin/v1/nodes/{device_id}/telemetry` | `false` | `5 s` | Depth, distance, fill %, quality flags, `source` tag |
| `civictwin/v1/nodes/{device_id}/status` | `true` | `30 s` | Heap, uptime, Wi-Fi/MQTT flags, alert state |
| `civictwin/v1/nodes/{device_id}/alerts` | `false` | Event | Hysteresis-filtered warning/critical transitions |
| `civictwin/v1/zones/{zone_id}/telemetry` | `false` | `5 s` | Zone-mapped telemetry stream |
| `civictwin/v1/zones/{zone_id}/status` | `true` | `30 s` | Zone heartbeat summary |
| `civictwin/v1/zones/{zone_id}/alerts` | `false` | Event | Zone threshold transition alerts |

### Telemetry Schema Highlights (`v1.0`)
- Required fields: `schema_version`, `device_id`, `zone_id`, `sequence` (`>= 0`), `timestamp` (UTC ISO-8601), `sensor_status` (`valid | invalid | stale | offline | simulated`), `source`.
- Optional analog rain fields: `rain_sensor_raw`, `rain_indicator_pct` (Wokwi potentiometer stand-in; uncalibrated relative indicator, never interpreted as `mm` or `mm/hr`, tagged with `rain_indicator_uncalibrated`).
- Optional `inflow_cm3_s`: metered inflow. Without it the twin infers the inflow.
- Freshness state thresholds (configurable in `backend/config.py`): `FRESH` (`<= 30 s`), `STALE` (`30–90 s`), `OFFLINE` (`> 90 s`).
- Edge alarm thresholds: `70.0%` warning, `85.0%` critical, with a `3.0%` hysteresis clearance band.

---

## Persistence Schema & Storage Roles

1. **SQLite (Primary Store, WAL Mode):** Stores validated telemetry rows (`telemetry` table, deduplicated on device, sequence and timestamp), zone states, and threshold alerts at `config.SQLITE_DB_PATH`. Inspectable read-only at `/api/database/tables` and `/api/database/records`.
2. **InfluxDB 2.x (optional copy):** A background thread copies the `telemetry` table into the bucket, tagged with device, zone, status and source. SQLite is its queue: the position reached is stored per bucket, so readings taken while InfluxDB was down, or refused the token, follow once it recovers. `/api/storage/influx/status` reports `connected` only when the server accepts the token and has the bucket; otherwise it says `unauthorized`, `bucket_missing` or `unreachable`, and how many readings are waiting. `scripts/check_influx.py` explains how to fix a refused token.

## Operating Modes

Each tank follows one kind of feed at a time, `simulated` or `physical` (`backend/operating_mode.py`). The first live reading decides. A physical node (`source: OBSERVED`) takes over from a simulated one, and the estimate starts again because the readings now describe another tank. Simulated readings never take over from a physical node: they are stored with the flag `source_not_in_use` and touch neither twin, status nor alarms, until an operator switches back with `PUT /api/twin/{tank}/mode`. Replayed history goes to its own zone, and scenarios are computed from a copy of the state; neither can reach a live twin.

---

## Core Service Endpoints

| Component | URL / Address | Function |
| :--- | :--- | :--- |
| Primary 3D Urban Twin | `http://127.0.0.1:8000/urban-twin` | Interactive MapLibre 3D terrain, comparison swipe & scenario studio |
| Interface | `http://127.0.0.1:8000/` | The five sections and System |
| Tank twin API | `/api/twin/state`, `/{tank}/history`, `/forecast`, `/gaps`, `/calibration`, `/scenario` | Live twin |
| Mitigation API | `/api/mitigation/options`, `/run` | Runs one storm with one assumption changed and explains the difference |
| Emergency API | `/api/emergency`, `POST /alerts/check` | Attributed directory; official alerts from NDMA SACHET, only when asked |
| Urban API Endpoints | `/api/urban/exposure`, `/neighbourhoods`, `/sensitivity`, `/report/pdf` | Spatial exposure, watershed/ward rollups, sweeps & A4 dossiers |
| Live Service Probes | `http://127.0.0.1:8000/api/services/status` | Real TCP/HTTP/DB health JSON for UI & verification |
| OpenAPI / Swagger UI | `http://127.0.0.1:8000/docs` | Full interactive REST documentation |
| InfluxDB 2.x UI | `http://127.0.0.1:8086` | Flux Data Explorer & time-series visualization |
| Node-RED Dashboard | `http://127.0.0.1:1880/ui/` | Secondary MQTT operational dashboard (flow editor at `/`) |
| Mosquitto MQTT | `tcp://127.0.0.1:1883` | Local MQTT message broker |

The interface is plain ES modules in `backend/app/static/console/` with one file per view. `shell.js` draws the header shared with the city map, `guide.js` holds the tour and the demonstrations, and `rig3d.js` draws the tanks from the dimensions in `tanks.json` and the state the API returns. It holds no model of its own. Pages load nothing from other hosts and poll the API; no build step.

The server makes one kind of outside request, and only when a person presses *Check official alerts*: `backend/app/sachet.py` reads the public CAP feed of NDMA SACHET, sending the ETag of files it already holds as their integration guide requires. Everything else works offline.

On start the twin replays the last hour of stored readings, so a short API restart resumes where it left off and the downtime becomes a gap. After longer than an hour it starts again from the first new reading.
