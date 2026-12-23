"""Bounded live-source discovery with honest offline and attribution behavior."""

from __future__ import annotations

import httpx

from app.services import opportunity_discovery as discovery


def _event(*, source_id: str = "event-1", title: str = "Youth build day", url: str = "https://events.example/build/") -> dict:
    return {
        "id": source_id,
        "name": title,
        "website": url,
        "start": "2027-03-10T10:00:00.000Z",
        "end": "2027-03-11T18:00:00.000Z",
        "city": "Pune",
        "country": "India",
        "countryCode": "IN",
        "virtual": False,
        "hybrid": True,
        "apac": True,
    }


def test_discovery_route_returns_attributed_real_fields_and_saved_link(client, monkeypatch):
    monkeypatch.setattr(discovery, "_CACHE", None)
    monkeypatch.setattr(discovery, "_CACHE_AT", None)
    monkeypatch.setattr(discovery, "_CACHE_UNTIL", 0.0)
    monkeypatch.setattr(discovery, "_RETRY_AFTER", 0.0)
    monkeypatch.setattr(discovery, "_download_events", lambda: discovery._normalise_items([_event()]))

    saved = client.post("/api/v1/opportunities", json={
        "kind": "COMPETITION",
        "title": "Youth build day",
        "organization": "Host pending confirmation",
        "source_url": "https://events.example/build",
        "source_label": "Hack Club Hackathons",
        "summary": "Saved from the public event listing.",
        "eligibility": "Confirm on the event page.",
        "relevance_score": 50,
    })
    assert saved.status_code == 201, saved.text

    response = client.get("/api/v1/opportunities/discover", params={"query": "pune", "limit": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "AVAILABLE"
    assert body["refreshed"] is True
    assert body["source"]["id"] == "hackclub-hackathons"
    assert body["source"]["attribution_required"] is True
    assert body["total"] == 1
    assert body["items"][0] == {
        "source_id": "event-1",
        "title": "Youth build day",
        "url": "https://events.example/build/",
        "start_at": "2027-03-10T10:00:00+00:00",
        "end_at": "2027-03-11T18:00:00+00:00",
        "city": "Pune",
        "state": None,
        "country": "India",
        "country_code": "IN",
        "virtual": False,
        "hybrid": True,
        "apac": True,
        "mlh_associated": None,
        "application_deadline": None,
        "eligibility": None,
        "saved_opportunity_id": saved.json()["id"],
    }


def test_discovery_uses_short_cache_and_does_not_mutate_cached_items(monkeypatch):
    calls = []

    def download():
        calls.append(1)
        return [discovery._normalise_items([_event()])[0]]

    monkeypatch.setattr(discovery, "_CACHE", None)
    monkeypatch.setattr(discovery, "_CACHE_AT", None)
    monkeypatch.setattr(discovery, "_CACHE_UNTIL", 0.0)
    monkeypatch.setattr(discovery, "_RETRY_AFTER", 0.0)
    monkeypatch.setattr(discovery, "_download_events", download)
    first = discovery.discover_hackathons(limit=10)
    first["items"][0]["title"] = "mutation outside cache"
    second = discovery.discover_hackathons(limit=10)
    assert len(calls) == 1
    assert first["attempted_at"] is not None
    assert second["attempted_at"] is None
    assert second["refreshed"] is False
    assert second["items"][0]["title"] == "Youth build day"


def test_discovery_reports_offline_and_stale_cache_without_fabricating_items(monkeypatch):
    monkeypatch.setattr(discovery, "_CACHE", None)
    monkeypatch.setattr(discovery, "_CACHE_AT", None)
    monkeypatch.setattr(discovery, "_CACHE_UNTIL", 0.0)
    monkeypatch.setattr(discovery, "_RETRY_AFTER", 0.0)
    monkeypatch.setattr(
        discovery,
        "_download_events",
        lambda: (_ for _ in ()).throw(httpx.ConnectError("private network detail")),
    )
    offline = discovery.discover_hackathons()
    assert offline["status"] == "UNAVAILABLE"
    assert offline["items"] == []
    assert offline["checked_at"] is None

    monkeypatch.setattr(discovery, "_CACHE", [discovery._normalise_items([_event()])[0]])
    monkeypatch.setattr(discovery, "_CACHE_AT", "2026-12-01T12:00:00+00:00")
    monkeypatch.setattr(discovery, "_CACHE_UNTIL", 0.0)
    monkeypatch.setattr(discovery, "_RETRY_AFTER", 0.0)
    stale = discovery.discover_hackathons()
    assert stale["status"] == "STALE"
    assert stale["checked_at"] == "2026-12-01T12:00:00+00:00"
    assert stale["attempted_at"] is not None
    assert stale["items"][0]["title"] == "Youth build day"


def test_discovery_skips_unusable_or_untrusted_records_without_inventing_fields():
    items = discovery._normalise_items([
        _event(),
        _event(source_id="duplicate", url="http://events.example/plain"),
        _event(source_id="missing-title", title="  "),
        {"id": "missing-date", "name": "No date listing", "website": "https://events.example/no-date"},
    ])
    assert [item["source_id"] for item in items] == ["event-1", "missing-date"]
    assert items[1]["start_at"] is None
    assert items[1]["application_deadline"] is None
    assert items[1]["eligibility"] is None
