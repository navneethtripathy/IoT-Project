"""
CivicTwin-R — Emergency directory (/api/emergency)

Serves data/reference/emergency_chennai.json: official numbers, links and guidance, each with its
source. Nothing here comes from the flood model or the tanks, and nothing contacts anyone. Official alerts are
fetched from NDMA SACHET only when a person presses the button that sends POST /alerts/check.
"""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, HTTPException

from backend import config
from backend.app import sachet

router = APIRouter(prefix="/api/emergency", tags=["emergency preparedness"])

DIRECTORY = config.DATA_DIR / "reference" / "emergency_chennai.json"
RECHECK_AFTER_DAYS = 180


@router.get("")
def directory():
    """The directory, and whether its last check against the sources is too long ago."""
    try:
        data = json.loads(DIRECTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise HTTPException(503, "The emergency directory could not be read. In an emergency in India, call 112.") from err
    age = (date.today() - date.fromisoformat(data["checked_on"])).days
    return {**data, "days_since_check": age, "check_overdue": age > RECHECK_AFTER_DAYS}


@router.post("/alerts/check")
def check_alerts():
    """Asks NDMA SACHET now which official alerts are valid for Chennai. The only outside request the server makes."""
    try:
        return sachet.check()
    except sachet.FeedError as err:
        raise HTTPException(502, f"{err} Open sachet.ndma.gov.in or call 1077.") from err
