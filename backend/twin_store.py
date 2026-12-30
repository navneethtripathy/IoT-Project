"""
CivicTwin-R — Persistence for twin output

Estimates and calibrations live in their own tables. Nothing the model produces is ever written to
the telemetry table, so a stored reading is always something a node actually sent.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS twin_estimates (
    tank_id TEXT NOT NULL,
    t TEXT NOT NULL,
    estimated_cm REAL NOT NULL,
    sigma_cm REAL NOT NULL,
    bridged_cm REAL,
    inflow_cm3_s REAL,
    outflow_cm3_s REAL,
    PRIMARY KEY (tank_id, t)
);
CREATE TABLE IF NOT EXISTS tank_calibrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tank_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    drainage_k REAL NOT NULL,
    r_squared REAL,
    rmse_cm REAL,
    num_samples INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS operating_modes (
    tank_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    since TEXT NOT NULL,
    reason TEXT NOT NULL
);
"""


class TwinStore:
    def __init__(self, db_path: str):
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def save_points(self, tank_id: str, points: list[dict]) -> None:
        """Stores estimates made while no usable reading existed. Bridged values overwrite causal ones."""
        rows = [
            (tank_id, p["t"], p["estimated_cm"], p["sigma_cm"], p.get("bridged_cm"),
             p.get("inflow_cm3_s"), p.get("outflow_cm3_s"))
            for p in points if p["kind"] == "gap_estimate"
        ]
        if not rows:
            return
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR REPLACE INTO twin_estimates VALUES (?,?,?,?,?,?,?)", rows)

    def estimates(self, tank_id: str, start: datetime, end: datetime, limit: int = 5000) -> list[dict]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM twin_estimates WHERE tank_id = ? AND t >= ? AND t <= ? ORDER BY t LIMIT ?",
                (tank_id, start.isoformat(), end.isoformat(), limit),
            )
            return [dict(r) for r in cur.fetchall()]

    def count_estimates(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM twin_estimates").fetchone()[0]

    def save_calibration(self, tank_id: str, k: float, r_squared: float, rmse_cm: float, n: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE tank_calibrations SET is_active = 0 WHERE tank_id = ?", (tank_id,))
            self._conn.execute(
                "INSERT INTO tank_calibrations (tank_id, created_at, drainage_k, r_squared, rmse_cm, num_samples) "
                "VALUES (?,?,?,?,?,?)",
                (tank_id, datetime.now(timezone.utc).isoformat(), k, r_squared, rmse_cm, n),
            )

    def clear_active_calibration(self, tank_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE tank_calibrations SET is_active = 0 WHERE tank_id = ?", (tank_id,))

    def active_calibration(self, tank_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tank_calibrations WHERE tank_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1",
                (tank_id,),
            ).fetchone()
            return dict(row) if row else None

    def calibrations(self, tank_id: str, limit: int = 20) -> list[dict]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM tank_calibrations WHERE tank_id = ? ORDER BY id DESC LIMIT ?", (tank_id, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def save_mode(self, tank_id: str, mode: str, since: str, reason: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO operating_modes VALUES (?,?,?,?)",
                               (tank_id, mode, since, reason))

    def load_mode(self, tank_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM operating_modes WHERE tank_id = ?", (tank_id,)).fetchone()
            return dict(row) if row else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()
