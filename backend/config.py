"""
CivicTwin-R — Shared Configuration Module

Loads settings from environment variables (.env file) with safe defaults.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ENV_FILE = _PROJECT_ROOT / ".env"
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE)
else:
    load_dotenv(_PROJECT_ROOT / ".env.example")

# MQTT
MQTT_BROKER_HOST: str = os.getenv("MQTT_BROKER_HOST", "localhost")
MQTT_BROKER_PORT: int = int(os.getenv("MQTT_BROKER_PORT", "1883"))
MQTT_USERNAME: str = os.getenv("MQTT_USERNAME", "")
MQTT_PASSWORD: str = os.getenv("MQTT_PASSWORD", "")
MQTT_CLIENT_ID: str = os.getenv("MQTT_CLIENT_ID", "civictwin_backend")
MQTT_TOPIC_PREFIX: str = os.getenv("MQTT_TOPIC_PREFIX", "civictwin/v1")
MQTT_QOS: int = 1

# InfluxDB
INFLUXDB_URL: str = os.getenv("INFLUXDB_URL", "http://localhost:8086")
INFLUXDB_TOKEN: str = os.getenv("INFLUXDB_TOKEN", "")
INFLUXDB_ORG: str = os.getenv("INFLUXDB_ORG", "civictwin")
INFLUXDB_BUCKET: str = os.getenv("INFLUXDB_BUCKET", "telemetry")
INFLUXDB_ENABLED: bool = os.getenv("INFLUXDB_ENABLED", "false").lower() == "true"

# Storage
STORAGE_BACKEND: str = os.getenv("STORAGE_BACKEND", "sqlite")
SQLITE_DB_PATH: str = os.getenv("SQLITE_DB_PATH", str(_PROJECT_ROOT / "data" / "civictwin.db"))

# API
API_HOST: str = os.getenv("API_HOST", "127.0.0.1")
API_PORT: int = int(os.getenv("API_PORT", "8000"))
API_DEBUG: bool = os.getenv("API_DEBUG", "false").lower() == "true"
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
CORS_ORIGINS: list[str] = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000,http://127.0.0.1:1880,http://localhost:1880",
    ).split(",")
    if origin.strip()
]

# Names the API answers to besides localhost and plain IP addresses; "backend" is the Docker service.
ALLOWED_HOSTS: list[str] = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "backend").split(",") if h.strip()]

# Digital Twin
TWIN_TIME_STEP_SEC: float = float(os.getenv("TWIN_TIME_STEP_SEC", "5"))
TWIN_DEFAULT_SCENARIO: str = os.getenv("TWIN_DEFAULT_SCENARIO", "normal")
RANDOM_SEED: int = int(os.getenv("RANDOM_SEED", "42"))
ENABLE_INTERNAL_SIMULATOR: bool = os.getenv("ENABLE_INTERNAL_SIMULATOR", "false").lower() == "true"

# Node-RED
NODERED_PORT: int = int(os.getenv("NODERED_PORT", "1880"))
NODERED_URL: str = os.getenv("NODERED_URL", f"http://127.0.0.1:{NODERED_PORT}").rstrip("/")

# Sensor Defaults
SENSOR_MAX_DISTANCE_CM: float = 400.0
SENSOR_MIN_DISTANCE_CM: float = 2.0
CONTAINER_HEIGHT_CM: float = 30.0
WATER_LEVEL_WARN_PCT: float = 70.0
WATER_LEVEL_CRIT_PCT: float = 85.0
WATER_LEVEL_HYSTERESIS_PCT: float = 3.0
STALE_READING_TIMEOUT_SEC: float = float(os.getenv("STALE_READING_TIMEOUT_SEC", "30.0"))
FRESHNESS_TIMEOUT_SEC: float = STALE_READING_TIMEOUT_SEC
OFFLINE_TIMEOUT_SEC: float = float(os.getenv("OFFLINE_TIMEOUT_SEC", "90.0"))

# Paths
DATA_DIR = _PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
GENERATED_DIR = DATA_DIR / "generated"
GEO_PROCESSED_DIR = DATA_DIR / "geo" / "processed"
RESULTS_DIR = _PROJECT_ROOT / "results"
PLOTS_DIR = RESULTS_DIR / "plots"
TABLES_DIR = RESULTS_DIR / "tables"
LOGS_DIR = RESULTS_DIR / "logs"

for d in [RAW_DIR, PROCESSED_DIR, GENERATED_DIR, PLOTS_DIR, TABLES_DIR, LOGS_DIR]:
    d.mkdir(parents=True, exist_ok=True)


def summary() -> dict:
    """Return a safe summary of current configuration (no secrets)."""
    return {
        "mqtt_broker": f"{MQTT_BROKER_HOST}:{MQTT_BROKER_PORT}",
        "mqtt_auth": "configured" if MQTT_USERNAME else "none",
        "storage_backend": STORAGE_BACKEND,
        "influxdb_enabled": INFLUXDB_ENABLED,
        "api_bind": f"{API_HOST}:{API_PORT}",
        "twin_time_step_sec": TWIN_TIME_STEP_SEC,
        "random_seed": RANDOM_SEED,
        "sensor_warn_pct": WATER_LEVEL_WARN_PCT,
        "sensor_crit_pct": WATER_LEVEL_CRIT_PCT,
        "sensor_hysteresis_pct": WATER_LEVEL_HYSTERESIS_PCT,
    }
