"""Shared test setup. Must run before backend.config is imported by any test module."""

import os
import tempfile
from pathlib import Path

# Landlab and NumPy oversubscribe cores when suites run side by side; one thread each is faster.
os.environ.setdefault("OMP_NUM_THREADS", "1")
# Starlette's TestClient calls the app as "testserver".
os.environ["ALLOWED_HOSTS"] = "backend,testserver"

# Tests must never write to the developer's database or talk to whatever broker happens to be running.
_tmp = Path(tempfile.mkdtemp(prefix="civictwin-tests-"))
if os.environ.get("CIVICTWIN_LIVE_TESTS") != "1":
    os.environ["SQLITE_DB_PATH"] = str(_tmp / "test.db")
    os.environ["STORAGE_BACKEND"] = "sqlite"
    os.environ["MQTT_BROKER_PORT"] = "1"
    os.environ["ENABLE_INTERNAL_SIMULATOR"] = "false"
