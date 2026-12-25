# Node-RED dashboard

A second, independent view of the system: it reads the broker directly and polls the API.

`docker compose up` builds an image with the dashboard nodes included. `scripts/showcase_start.sh` starts it natively if `nodered_runtime/` is installed ([docs/SETUP.md](../docs/SETUP.md)).

- Dashboard: <http://127.0.0.1:1880/ui/>
- Flow editor: <http://127.0.0.1:1880/>

Three environment variables tell the flows where to connect: `BACKEND_URL`, `MQTT_BROKER_HOST` and `MQTT_BROKER_PORT`. Both start methods set them. If you import `flows.json` into your own Node-RED, set them before starting it. The flows use `node-red-dashboard` 3.x, not the newer `@flowfuse/node-red-dashboard`.

The editor has no login. Keep it on this computer.
