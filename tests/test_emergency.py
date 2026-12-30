"""The emergency directory and the optional reading of official alerts. No test uses the network."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import sachet
from backend.app.main import app

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


def cap(ident="IN-1", code="568", area="8 districts of Tamil Nadu", expires="2026-12-29T16:00:00+05:30", status="Actual", kind="Alert", refs=""):
    return f"""<cap:alert xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2"><cap:identifier>{ident}</cap:identifier><cap:sender>IMD-Chennai</cap:sender>
<cap:sent>2026-12-29T12:46:36+05:30</cap:sent><cap:status>{status}</cap:status><cap:msgType>{kind}</cap:msgType><cap:scope>Public</cap:scope><cap:references>{refs}</cap:references>
<cap:info><cap:language>ta</cap:language><cap:event>மழை</cap:event></cap:info>
<cap:info><cap:language>en-IN</cap:language><cap:event>Moderate Rain</cap:event><cap:severity>Moderate</cap:severity><cap:expires>{expires}</cap:expires><cap:headline>Rain</cap:headline>
<cap:area><cap:areaDesc>{area}</cap:areaDesc><cap:geocode><cap:valueName>LGD District Code</cap:valueName><cap:value>{code}</cap:value></cap:geocode></cap:area></cap:info></cap:alert>"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(sachet, "_last", None)
    monkeypatch.setattr(sachet, "_files", {})


def valid(*files):
    return [a["id"] for a in sachet.current_for_chennai([sachet.parse_alert("1", f) for f in files], NOW)]


def test_directory_lists_every_number_with_a_source():
    with TestClient(app) as client:
        d = client.get("/api/emergency").json()
    assert {x["number"] for x in d["lines"]} == {"112", "1070", "1077", "1913", "108", "101"}
    known = {s["id"] for s in d["sources"]}
    used = [x["sources"] for x in d["lines"]] + [p["sources"] for g in d["guidance"] for p in g["points"]]
    assert all(s and set(s) <= known for s in used)
    assert all(s["url"].startswith("https://") and ".gov.in" in s["url"] or ".nic.in" in s["url"] for s in d["sources"] + d["warnings"])
    # A line may only claim a page was read if the source records the day.
    read = {s["id"] for s in d["sources"] if s["read_on"]}
    assert all(set(x["sources"]) & read for x in d["lines"] if x["confirmed"] == "read")


def test_old_directory_says_so(monkeypatch):
    from backend.app import emergency_routes

    monkeypatch.setattr(emergency_routes, "RECHECK_AFTER_DAYS", -100_000)
    assert emergency_routes.directory()["check_overdue"]


def test_reads_the_english_text_and_the_district_code():
    a = sachet.parse_alert("1", cap())
    assert a["event"] == "Moderate Rain" and a["for_chennai"]
    assert not sachet.parse_alert("1", cap(code="10"))["for_chennai"]


def test_expired_test_cancelled_and_replaced_alerts_are_not_shown():
    ref = "IMD-Chennai,IN-1,2026-12-29T12:46:36+05:30"
    assert valid(cap()) == ["IN-1"]
    assert valid(cap(expires="2026-12-29T13:00:00+05:30")) == []
    assert valid(cap(expires="")) == [] and valid(cap(expires="2026-12-30T13:00:00")) == []
    assert valid(cap(status="Test")) == [] and valid(cap(status="Exercise")) == []
    assert valid(cap(), cap("IN-2", kind="Cancel", refs=ref)) == []
    assert valid(cap(), cap("IN-3", kind="Update", refs=ref)) == ["IN-3"]


def test_a_file_with_a_dtd_is_refused():
    with pytest.raises(sachet.FeedError):
        sachet.parse_alert("1", '<!DOCTYPE a [<!ENTITY b "c">]>' + cap())


def test_sends_the_etag_and_falls_back_to_the_last_result(monkeypatch):
    calls = []

    def get(url, etag=None):
        calls.append((url, etag))
        if url == sachet.FEED:
            return 200, f'CAP <a href="{sachet.alert_url("1234567")}">x</a>', ""
        return (304, "", etag) if etag else (200, cap(), '"tag"')

    monkeypatch.setattr(sachet, "_get", get)
    assert len(sachet.check(NOW)["alerts"]) == 1
    n = len(calls)
    sachet.check(NOW + timedelta(seconds=10))
    assert len(calls) == n, "asked again within a minute"
    assert len(sachet.check(NOW + timedelta(minutes=2))["alerts"]) == 1
    assert calls[-1][1] == '"tag"'

    def down(url, etag=None):
        raise sachet.FeedError("SACHET could not be reached.")

    monkeypatch.setattr(sachet, "_get", down)
    r = sachet.check(NOW + timedelta(minutes=5))
    assert r["stale"] and r["checked_at"] == (NOW + timedelta(minutes=2)).isoformat()
    # An alert that ran out since then is dropped even while offline.
    assert sachet.check(NOW + timedelta(hours=9))["alerts"] == []


def test_offline_without_an_earlier_result_is_an_error_not_an_all_clear(monkeypatch):
    def down(url, etag=None):
        raise sachet.FeedError("SACHET could not be reached.")

    monkeypatch.setattr(sachet, "_get", down)
    with TestClient(app) as client:
        r = client.post("/api/emergency/alerts/check")
        assert r.status_code == 502 and "1077" in r.json()["detail"]
        assert client.get("/api/emergency/alerts/check").status_code == 405
