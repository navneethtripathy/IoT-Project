"""
CivicTwin-R — Which feed each tank's twin follows

A software node and a physical node can report under the same name. Mixing them would give a twin
that describes neither tank, so every tank follows exactly one kind of feed at a time:

- the first live reading decides it;
- a physical reading takes over from simulated ones, because a real sensor is present;
- simulated readings never take over from physical ones. Only an operator can switch back.

Readings from the kind not in use are stored and labelled, and change nothing else.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Callable, Optional

logger = logging.getLogger("civictwin.operating_mode")

SIMULATED = "simulated"
PHYSICAL = "physical"
MODES = (SIMULATED, PHYSICAL)
NOT_IN_USE = "source_not_in_use"

_KIND = {"PYTHON_SIMULATED": SIMULATED, "WOKWI_SIMULATED": SIMULATED, "OBSERVED": PHYSICAL}


def feed_kind(source) -> Optional[str]:
    """Kind of live feed a provenance tag belongs to; None for replays, estimates and imputed values."""
    return _KIND.get(getattr(source, "value", str(source)))


class OperatingModes:
    """Thread-safe record of the feed in use for each node."""

    def __init__(self, nodes: dict[str, str], load: Callable[[str], Optional[dict]] = lambda _t: None,
                 save: Callable[[str, str, str, str], None] = lambda *_a: None):
        """nodes maps node_id to tank_id. load and save persist the choice across restarts."""
        self._tank_of = dict(nodes)
        self._save = save
        self._lock = threading.RLock()
        self._on_change: list[Callable[[str, str], None]] = []
        self._state = {}
        for tank_id in nodes.values():
            saved = load(tank_id) or {}
            self._state[tank_id] = {
                "mode": saved.get("mode"), "since": saved.get("since"), "reason": saved.get("reason"),
                "set_aside": 0, "set_aside_last": None, "set_aside_source": None,
            }

    def on_change(self, callback: Callable[[str, str], None]) -> None:
        """callback(tank_id, mode) runs whenever a tank moves from one kind of feed to the other."""
        self._on_change.append(callback)

    def accept(self, node_id: str, source, usable: bool = True) -> bool:
        """
        True if a live message from this node belongs to the feed in use. An unusable reading proves
        no working sensor, so it never causes a takeover.
        """
        tank_id = self._tank_of.get(node_id)
        kind = feed_kind(source)
        if tank_id is None or kind is None:
            return True
        with self._lock:
            state = self._state[tank_id]
            if state["mode"] == kind:
                return True
            if state["mode"] is None:
                self._set(tank_id, kind, "first live reading")
                return True
            if kind == PHYSICAL and usable:
                self._set(tank_id, kind, "a physical node started reporting")
                return True
            state["set_aside"] += 1
            state["set_aside_last"] = datetime.now(timezone.utc).isoformat()
            state["set_aside_source"] = getattr(source, "value", str(source))
            return False

    def select(self, tank_id: str, mode: str) -> dict:
        """Operator choice of feed."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        with self._lock:
            if self._state[tank_id]["mode"] != mode:
                self._set(tank_id, mode, "chosen by the operator")
            return self.describe(tank_id)

    def mode(self, tank_id: str) -> Optional[str]:
        with self._lock:
            return self._state[tank_id]["mode"]

    def describe(self, tank_id: str) -> dict:
        with self._lock:
            return dict(self._state[tank_id])

    def _set(self, tank_id: str, mode: str, reason: str) -> None:
        state = self._state[tank_id]
        previous = state["mode"]
        since = datetime.now(timezone.utc).isoformat()
        state.update(mode=mode, since=since, reason=reason, set_aside=0, set_aside_last=None,
                     set_aside_source=None)
        self._save(tank_id, mode, since, reason)
        if previous is not None:
            logger.warning("%s now follows its %s node (%s); its estimate starts again", tank_id, mode, reason)
            for callback in self._on_change:
                callback(tank_id, mode)
