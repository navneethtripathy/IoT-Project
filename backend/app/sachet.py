"""
CivicTwin-R — Official alerts from NDMA SACHET, read only when a person asks

SACHET publishes its alerts as a list and one CAP 1.2 file per alert, with an integration guide that
requires consumers to send the ETag of a file they already hold
(https://sachet.ndma.gov.in/docs/Integration_Guide_For_Agencies.pdf).

Nothing here runs on its own. Alerts are kept in memory, never mixed with model output, and shown
only while they are valid.
"""

from __future__ import annotations

import re
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET  # nosec B405 - documents with a DTD are refused before parsing
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

BASE = "https://sachet.ndma.gov.in/cap_public_website"
FEED = f"{BASE}/rss/rss_india.xml"
CHENNAI_LGD = "568"  # Local Government Directory code that the alerts naming Chennai carry
MIN_INTERVAL_S = 60
TIMEOUT_S = 15
MAX_BYTES = 2_000_000
NS = {"c": "urn:oasis:names:tc:emergency:cap:1.2"}

_lock = threading.Lock()
_files: dict[str, tuple[str, dict]] = {}  # identifier -> (ETag, parsed alert)
_last: dict | None = None


class FeedError(RuntimeError):
    """The feed could not be read or was not what it should be."""


def alert_url(identifier: str) -> str:
    return f"{BASE}/FetchXMLFile?identifier={identifier}"


def _get(url: str, etag: str | None = None) -> tuple[int, str, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "CivicTwin-R", **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as r:  # nosec B310 - fixed https address
            body = r.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise FeedError("SACHET sent more data than expected.")
            return r.status, body.decode("utf-8", "replace"), r.headers.get("ETag", "")
    except urllib.error.HTTPError as err:
        if err.code == 304:
            return 304, "", etag or ""
        raise FeedError(f"SACHET answered with status {err.code}.") from err
    except OSError as err:
        raise FeedError("SACHET could not be reached.") from err


def parse_alert(identifier: str, text: str) -> dict:
    """The fields shown to a person, from one CAP file."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise FeedError("SACHET sent a file that is not a plain CAP alert.")
    try:
        root = ET.fromstring(text)  # nosec B314 - no DTD, size limited
    except ET.ParseError as err:
        raise FeedError("SACHET sent a file that could not be read.") from err

    def first(node, tag):
        return (node.findtext(f"c:{tag}", "", NS) or "").strip() if node is not None else ""

    infos = root.findall("c:info", NS)
    info = next((i for i in infos if first(i, "language").lower().startswith("en")), infos[0] if infos else None)
    codes = {
        (g.findtext("c:value", "", NS) or "").strip()
        for i in infos
        for g in i.findall("c:area/c:geocode", NS)
        if "LGD District" in (g.findtext("c:valueName", "", NS) or "")
    }
    areas = "; ".join(filter(None, (first(a, "areaDesc") for i in infos for a in i.findall("c:area", NS))))
    return {
        "id": first(root, "identifier"),
        "sender": first(root, "sender"),
        "sent": first(root, "sent"),
        "status": first(root, "status"),
        "type": first(root, "msgType"),
        "scope": first(root, "scope"),
        "replaces": [r.split(",")[1] for r in first(root, "references").split() if r.count(",") >= 2],
        "event": first(info, "event"),
        "severity": first(info, "severity"),
        "certainty": first(info, "certainty"),
        "effective": first(info, "effective"),
        "expires": first(info, "expires"),
        "headline": first(info, "headline") or first(info, "description"),
        "instruction": first(info, "instruction"),
        "area": areas,
        "for_chennai": CHENNAI_LGD in codes or "chennai" in areas.lower(),
        "url": alert_url(identifier),
    }


def _time(value: str) -> datetime | None:
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    return t if t.tzinfo else None


def current_for_chennai(alerts: list[dict], now: datetime) -> list[dict]:
    """Real, public alerts for Chennai that have not expired, been cancelled or been replaced."""
    replaced = {r for a in alerts if a["type"] in ("Cancel", "Update") for r in a["replaces"]}

    def valid(a: dict) -> bool:
        ends = _time(a["expires"])
        return (
            a["for_chennai"]
            and a["status"] == "Actual"
            and a["scope"] == "Public"
            and a["type"] in ("Alert", "Update")
            and a["id"] not in replaced
            and ends is not None
            and ends > now
        )

    return sorted(filter(valid, alerts), key=lambda a: a["sent"], reverse=True)


def _load(identifier: str) -> dict:
    held = _files.get(identifier)
    status, text, etag = _get(alert_url(identifier), held[0] if held else None)
    if status == 304 and held:
        return held[1]
    alert = parse_alert(identifier, text)
    _files[identifier] = (etag, alert)
    return alert


def check(now: datetime | None = None) -> dict:
    """Reads the feed once. On failure returns the last result, marked stale, if there is one."""
    global _last
    now = now or datetime.now(UTC)
    with _lock:
        if _last and (now - _time(_last["checked_at"])).total_seconds() < MIN_INTERVAL_S:
            return _view(now, stale=False)
        try:
            _, page, _ = _get(FEED)
            ids = list(dict.fromkeys(re.findall(r"FetchXMLFile\?identifier=(\d{6,32})\b", page)))
            if not ids and "CAP" not in page:
                raise FeedError("SACHET did not send its alert list.")
            with ThreadPoolExecutor(4) as pool:
                alerts = list(pool.map(_load, ids))
        except FeedError as err:
            if not _last:
                raise
            return _view(now, stale=True, problem=str(err))
        for gone in set(_files) - set(ids):
            del _files[gone]
        _last = {"checked_at": now.isoformat(), "alerts": alerts}
        return _view(now, stale=False)


def _view(now: datetime, stale: bool, problem: str = "") -> dict:
    return {
        "source": "NDMA SACHET",
        "source_url": "https://sachet.ndma.gov.in/",
        "checked_at": _last["checked_at"],
        "stale": stale,
        "problem": problem,
        "alerts_in_feed": len(_last["alerts"]),
        "alerts": current_for_chennai(_last["alerts"], now),
    }
