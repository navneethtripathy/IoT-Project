# Setup

## 1. Requirements

- Python 3.11 or newer (CI uses 3.12)
- Mosquitto (`brew install mosquitto` or `apt install mosquitto`)
- Optional: InfluxDB 2.x, and Node.js 20+ for Node-RED
- Optional: Docker, which replaces all of the above

## 2. Install

```bash
git clone https://github.com/navneethtripathy/IoT-Project.git
cd IoT-Project
./scripts/setup.sh
```

`setup.sh` creates a virtual environment in `.venv` (or uses the active one), installs the package, creates `.env` from `.env.example` with random local credentials, and prepares InfluxDB if it is installed. `.env` is ignored by git. The start script finds `.venv` by itself; run `source .venv/bin/activate` before using `python`, `pytest` or `make` directly.

For the Node-RED dashboard outside Docker:

```bash
mkdir -p nodered_runtime && npm install --prefix nodered_runtime node-red@4 node-red-dashboard@3.6.5
```

## 3. Run

```bash
./scripts/showcase_start.sh    # broker, API, two simulated nodes, and InfluxDB and Node-RED if installed
./scripts/showcase_verify.sh   # checks each service
./scripts/showcase_stop.sh     # stops only what the start script launched
```

### Docker

```bash
docker compose --profile simulator up -d --build
```

Leave out `--profile simulator` when real nodes are connected. The API container runs as uid 1000 and writes to `./data` and `./results`. If your user id differs, add `UID` and `GID` to `.env` (`id -u`, `id -g`).

## 4. Configuration

Settings come from the environment or `.env`; `backend/config.py` holds the defaults.

| Variable | Default | |
| :--- | :--- | :--- |
| `API_HOST`, `API_PORT` | `127.0.0.1`, `8000` | API address |
| `ALLOWED_HOSTS` | `backend` | Extra host names the API may be opened under; `localhost` and IP addresses always work |
| `CORS_ORIGINS` | ports 8000 and 1880 on this computer | Other origins whose pages may change things |
| `MQTT_BROKER_HOST`, `MQTT_BROKER_PORT` | `localhost`, `1883` | Broker |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | empty | Broker login |
| `SQLITE_DB_PATH` | `data/civictwin.db` | Main database |
| `INFLUXDB_ENABLED`, `INFLUXDB_URL`, `INFLUXDB_ORG`, `INFLUXDB_BUCKET`, `INFLUXDB_TOKEN` | `false`, … | Optional second store |
| `STALE_READING_TIMEOUT_SEC`, `OFFLINE_TIMEOUT_SEC` | `30`, `90` | When a node counts as late, then offline |
| `TANK_CONFIG_PATH` | `digital_twin/tanks.json` | Tank definitions |
| `NODERED_URL` | `http://localhost:1880/ui/` | Where the API looks for Node-RED |
| `LOG_LEVEL` | `INFO` | |

Tank size, calibration, probe height and expected noise are in `digital_twin/tanks.json`. The firmware has a copy in `firmware/esp32/src/node_config.h`, and a test fails if the two disagree.

## 5. Connect real nodes

The default broker accepts connections from this computer only, without a login. For ESP32 nodes on the network use the configuration that requires one:

```bash
mosquitto_passwd -c mqtt/passwords civictwin_backend
mosquitto_passwd mqtt/passwords node_01
mosquitto_passwd mqtt/passwords node_02
mosquitto -c mqtt/mosquitto_lan.conf
```

Put the backend login in `.env` and each node's login in its `secrets.h`. A node can only publish under its own name: the broker limits its topics, and the API refuses a message whose content names a different node or zone than its topic. Traffic is not encrypted, so keep the bench on a private network. Wiring, flashing and the bring-up checklist are in [firmware/esp32/README.md](../firmware/esp32/README.md).

## 6. Tests

```bash
make lint          # ruff and bandit
pytest --ignore=tests/test_influxdb.py --ignore=tests/test_live_showcase_integration.py tests/
```

With the stack running:

```bash
INFLUXDB_ENABLED=true pytest tests/test_influxdb.py       # needs INFLUXDB_TOKEN in .env
CIVICTWIN_LIVE_TESTS=1 pytest tests/test_live_showcase_integration.py
pip install -e ".[browser]" && playwright install chromium
python scripts/verify_browser_qa.py                       # add --screenshots to refresh showcase/screenshots
```

The live tests start and stop faults on the simulated nodes. Set `CHROME_PATH` to use an installed Chrome.

## 7. Reproduce the results

```bash
python -m experiments.run_twin_validation
python -m experiments.run_three_method_reconstruction
python -m experiments.run_experiments
```

Seeds are fixed, so the accuracy tables come out the same. Latency depends on the machine.

To download and process the map data again (about 560 MB):

```bash
python scripts/acquire_chennai_geodata.py
python scripts/process_chennai_geodata.py
```

## 8. Changing the interface

The files under `backend/app/static/console/` are served as they are; there is no build. The city map also uses a small generated stylesheet. After adding a utility class to `urban_twin.html`, regenerate it:

```bash
printf '@tailwind base;\n@tailwind utilities;\n' > /tmp/map.in.css
npx -y tailwindcss@3.4.17 -i /tmp/map.in.css -o backend/app/static/css/map-utilities.css --content backend/app/templates/urban_twin.html --minify
```
