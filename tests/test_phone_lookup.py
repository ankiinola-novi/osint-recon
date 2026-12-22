"""Milestone 1 end-to-end tests (offline only, no network calls)."""

from __future__ import annotations

from fastapi.testclient import TestClient

VALID_PK = "+923001234567"


def test_phone_lookup_offline(client: TestClient) -> None:
    resp = client.post("/api/phone", json={"number": VALID_PK})
    assert resp.status_code == 200
    data = resp.json()

    assert data["e164"] == VALID_PK
    assert data["valid"] is True
    assert data["possible"] is True
    assert data["country_code"] == "92"
    assert data["region"] == "Pakistan"
    assert data["carrier"] == "Jazz"
    assert data["carrier_confidence"] >= 80
    assert data["line_type"] == "mobile"
    assert data["timezones"] == ["Asia/Karachi"]
    assert "libphonenumber_local" in data["sources"]
    assert "phone_static" in data["sources"]
    assert data["errors"] == []

    fields = {entry["key"]: entry for entry in data["fields"]}
    for key in ("valid", "carrier", "region", "line_type", "timezones"):
        assert fields[key]["source"] in {"libphonenumber_local", "phone_static"}
        assert 0 <= fields[key]["confidence"] <= 100
        assert fields[key]["timestamp"]


def test_local_03xx_normalization(client: TestClient) -> None:
    resp = client.post("/api/phone", json={"number": "0300 1234567"})
    assert resp.status_code == 200
    assert resp.json()["e164"] == VALID_PK


def test_unparseable_number_returns_422(client: TestClient) -> None:
    resp = client.post("/api/phone", json={"number": "not-a-number"})
    assert resp.status_code == 422


def test_cache_hit_clear_and_no_cache(client: TestClient) -> None:
    assert client.post("/api/cache/clear").json()["cleared"] >= 0

    first = client.post("/api/phone", json={"number": VALID_PK}).json()
    assert all(entry["from_cache"] is False for entry in first["fields"])

    second = client.post("/api/phone", json={"number": VALID_PK}).json()
    assert all(entry["from_cache"] is True for entry in second["fields"])
    assert second["carrier"] == first["carrier"]

    bypass = client.post("/api/phone?no-cache=true", json={"number": VALID_PK}).json()
    assert all(entry["from_cache"] is False for entry in bypass["fields"])

    cleared = client.post("/api/cache/clear").json()["cleared"]
    assert cleared >= 1
    after = client.post("/api/phone", json={"number": VALID_PK}).json()
    assert all(entry["from_cache"] is False for entry in after["fields"])


def test_provider_disable(client: TestClient) -> None:
    resp = client.post(
        "/api/phone",
        json={
            "number": VALID_PK,
            "disabled_providers": ["libphonenumber_local", "phone_static", "pk_prefix_table"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is None
    assert data["carrier"] is None
    assert data["fields"] == []
    assert data["sources"] == []


def test_provider_listing(client: TestClient) -> None:
    resp = client.get("/api/providers")
    assert resp.status_code == 200
    names = {p["name"]: p for p in resp.json()["providers"]}
    assert "libphonenumber_local" in names
    assert names["libphonenumber_local"]["enabled"] is True
    assert names["libphonenumber_local"]["kind"] == "phone"
