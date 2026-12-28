# Service addresses

| Service | Address | Notes |
| :--- | :--- | :--- |
| Interface | <http://127.0.0.1:8000/> | `/showcase` still works |
| City map | <http://127.0.0.1:8000/urban-twin> | |
| API reference | <http://127.0.0.1:8000/docs> | Every endpoint, always current |
| Health | <http://127.0.0.1:8000/health> | |
| Service status | <http://127.0.0.1:8000/api/services/status> | |
| Node-RED | <http://127.0.0.1:1880/ui/> | Editor at `/` |
| InfluxDB | <http://127.0.0.1:8086/> | Login in `.env` |
| Mosquitto | `mqtt://127.0.0.1:1883` | Loopback only, no login |

Logs and process ids of services started by `showcase_start.sh` are in `.run/`. MQTT topics are listed in [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).
