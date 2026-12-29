#!/usr/bin/env python3
"""Checks that a running InfluxDB accepts the token and bucket in .env, and says how to fix it if not."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402
from backend.storage_influx import InfluxDBStorage, MirrorError  # noqa: E402

FIX = """       InfluxDB was already set up before this project, so it has other credentials. Either
         - create a token for this project and put it in .env as INFLUXDB_TOKEN:
             influx bucket create --name {bucket} --org {org}
             influx auth create --org {org} --all-access
         - or set INFLUXDB_ENABLED=false in .env.
       SQLite keeps every reading meanwhile, and they are copied once InfluxDB accepts the token."""


def main() -> int:
    if not config.INFLUXDB_ENABLED:
        print("[OK] InfluxDB is switched off in .env; SQLite stores the readings.")
        return 0
    influx = InfluxDBStorage()
    try:
        influx.check_access()
        print(f"[OK] InfluxDB accepts the token (org={config.INFLUXDB_ORG}, bucket={config.INFLUXDB_BUCKET}).")
        return 0
    except MirrorError as e:
        print(f"[WARN] {e}.")
        if e.state in ("unauthorized", "bucket_missing"):
            print(FIX.format(org=config.INFLUXDB_ORG, bucket=config.INFLUXDB_BUCKET))
        return 1
    finally:
        influx.close()


if __name__ == "__main__":
    sys.exit(main())
