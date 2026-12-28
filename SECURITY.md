# Security Policy & Responsible Disclosure

## Deployment & Threat Model

**CivicTwin-R** is designed for local research, teaching, and technical demonstration on isolated loopback interfaces (`127.0.0.1` / `localhost`):

- FastAPI (`127.0.0.1:8000`), standalone Mosquitto (`mqtt/mosquitto_local.conf`), and Docker host bindings (`docker-compose.yml`) default to loopback (`127.0.0.1`).
- UI and telemetry ingestion run unauthenticated on localhost by default for research repeatability; for real nodes on a private network use `mqtt/mosquitto_lan.conf`, which requires a login and limits each node to its own topics; **do not expose CivicTwin-R services to the public internet without adding TLS termination, API/broker authentication (`allow_anonymous false` + MQTT password file), and reverse-proxy access controls**.
- Loopback keeps other machines out, but not web pages open in the same browser. The API therefore refuses host names it does not know (DNS rebinding) and changes requested by another site's page, and the local broker offers no WebSocket listener. This is not a login: any program or user on the same computer can still read and change everything.
- The Node-RED editor has no login and can run commands as the user who started it. It listens on loopback only; do not publish port 1880. To run the dashboard without the editor, set `httpAdminRoot: false` in its settings file.
- Local runtime secrets reside exclusively in gitignored `.env` (`.env.example` contains placeholders only; `./scripts/setup.sh` generates randomized local credentials with `chmod 600 .env`).

## Supported Versions

Only the latest state on the `main` branch of [`navneethtripathy/IoT-Project`](https://github.com/navneethtripathy/IoT-Project) is maintained for security fixes.

## Known Dependency Advisory

Pillow 13.0.0, the newest release, has [CVE-2026-137940](https://nvd.nist.gov/vuln/detail/CVE-2026-137940): an `ImageMath` division or modulo by −1 on a crafted 32-bit image crashes the process. This project never calls `ImageMath`, accepts no image uploads and only opens images it made itself, so the fault cannot be reached through it. CI ignores this one advisory and fails on any other; remove `--ignore-vuln` from `.github/workflows/ci.yml` and raise the minimum in `pyproject.toml` once a fixed release exists.

## Reporting a Vulnerability

If you discover a security or privacy issue in this repository:

1. **Do not** disclose exploit details or credentials publicly in issues or pull requests.
2. Report privately via **GitHub Security Advisories** (`Security` tab -> `Report a vulnerability`) at [`https://github.com/navneethtripathy/IoT-Project/security/advisories`](https://github.com/navneethtripathy/IoT-Project/security/advisories).
3. Include reproduction steps, affected component/file paths, and potential impact. Maintainers will review and patch legitimate issues on `main`.

## Historical Credential Hygiene Notice

Commits prior to `b0fb8de` included default development InfluxDB credential strings in environment templates. Those local tokens have been revoked/rotated and removed from `.env.example`, though immutable Git commit history still contains those earlier commits. Never reuse historical default tokens or expose development InfluxDB instances externally.
