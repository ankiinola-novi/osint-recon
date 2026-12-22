"""Fixture-driven parser tests including malformed, hostile, and error-200 payloads."""

from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.http_client import fetch, parse_retry_after
from app.providers.base_provider import ProviderContext
from app.providers.ct_logs import CtLogsProvider
from app.providers.dork_google import DorkGoogleProvider
from app.providers.emailrep import EmailrepProvider
from app.providers.gravatar_deep import GravatarDeepProvider
from app.providers.grep_app import GrepAppProvider
from app.providers.paste_search import PasteSearchProvider
from app.providers.tenant_recon import TenantReconProvider
from app.providers.truecaller_web import TruecallerWebProvider
from app.providers.whatsapp_deep import WhatsappDeepProvider

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(provider: str, name: str) -> bytes:
    return (FIXTURES / provider / name).read_bytes()


def ctx(email: str = "ayesha@example.com", e164: str = "+923001234567") -> ProviderContext:
    return ProviderContext(
        normalized_input=email,
        config=Settings(),
        normalized_email=email,
        local_part=email.split("@")[0],
        domain=email.split("@")[1],
        e164=e164,
    )


def test_numverify_error_200_and_truncated_json() -> None:
    from app.providers._engines import safe_json
    from app.providers.numverify import NumverifyProvider

    assert safe_json(fixture("numverify", "truncated.json")) == {}
    assert safe_json(fixture("numverify", "error_200.html")) == {}
    assert safe_json(fixture("numverify", "ok.json"))["carrier"] == "Jazz"
    assert NumverifyProvider().name == "numverify"


def test_tenant_recon_ok_and_error_200() -> None:
    p = TenantReconProvider()
    ok = p.parse_response(ctx(), 200, fixture("tenant_recon", "ok.json"), "sha1")
    assert ok[0].value["federation_brand"] == "Acme Corp"
    err = p.parse_response(ctx(), 200, fixture("tenant_recon", "error_200.html"), "sha2")
    assert err == []


def test_gravatar_profile_and_empty_body() -> None:
    p = GravatarDeepProvider()
    ok = {
        f.key: f.value
        for f in p.parse_response(ctx(), 200, fixture("gravatar_deep", "ok.json"), "sha")
    }
    assert ok["gravatar"]["display_name"] == "Ayesha K."
    assert {f.key: f.value for f in p.parse_response(ctx(), 200, b"", None)}[
        "gravatar_present"
    ] is False
    assert (
        p.parse_response(ctx(), 200, fixture("gravatar_deep", "empty.json"), None)[0].value is False
    )


def test_whatsapp_entity_soup_and_invalid_number() -> None:
    p = WhatsappDeepProvider()
    ok = p.parse_response(ctx(), 200, fixture("whatsapp_deep", "business.html"), "sha")
    values = {f.key: f.value for f in ok}
    assert values["whatsapp_registered"] is True
    assert "Catering & Events — Open 9am" in values["whatsapp_about"]
    assert values["whatsapp_business"] is True
    invalid = p.parse_response(ctx(), 200, fixture("whatsapp_deep", "invalid.html"), "sha")
    assert {f.key: f.value for f in invalid}["whatsapp_registered"] is False
    soup = p.parse_response(ctx(), 200, fixture("whatsapp_deep", "entity_soup.html"), "sha")
    assert {f.key: f.value for f in soup}["whatsapp_name"] == "José & Co"


def test_truecaller_captcha_200_has_no_fabricated_names() -> None:
    p = TruecallerWebProvider()
    blocked = p.parse_response(ctx(), 200, fixture("truecaller_web", "error_200.html"), "sha")
    assert all(f.key == "scrape_status" for f in blocked)
    ok = p.parse_response(ctx(), 200, fixture("truecaller_web", "ok.html"), "sha")
    assert any(f.key == "name_candidates" and "Ayesha Khattak" in f.value for f in ok)


def test_dork_captcha_and_dedicated_domain_filter() -> None:
    p = DorkGoogleProvider()
    assert p.parse_hits(ctx(), 200, fixture("dork_google", "captcha.html"), "sha") == []
    hits = p.parse_hits(ctx(), 200, fixture("dork_google", "ok.html"), "sha")
    assert len(hits) == 2


def test_grep_app_masks_secrets() -> None:
    import json

    p = GrepAppProvider()
    body = json.dumps(
        {
            "hits": {
                "hits": [
                    {
                        "repo": {"raw": "org/repo"},
                        "path": "config.py",
                        "content": {"snippet": "api_key='supersecretvalue123'"},
                    }
                ]
            }
        }
    ).encode()
    fields = p.parse_response(ctx(), 200, body, "sha")
    assert "[masked]" in fields[0].value[0]["snippet"]
    assert "supersecretvalue123" not in fields[0].value[0]["snippet"]


def test_ct_logs_truncated_json_and_empty() -> None:
    p = CtLogsProvider()
    assert p.parse_response(ctx(), 200, b"", None) == []
    assert p.parse_response(ctx(), 200, b'[{"name_value": "ai', None) == []


def test_paste_search_truncated_json() -> None:
    p = PasteSearchProvider()
    assert p.parse_response(ctx(), 200, fixture("paste_search", "truncated.json"), None) == []
    fields = p.parse_response(ctx(), 200, fixture("paste_search", "ok.json"), "sha")
    assert fields[0].value[0]["date"] == "2025-01-01"


@pytest.mark.asyncio
async def test_429_retry_after_and_15s_hang_timeout() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="slow down")
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        resp = await fetch(client, "https://example.org/test", timeout=1.0)
        assert resp.status_code == 200
        assert calls["n"] == 2
    assert parse_retry_after("2") == 2.0

    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("simulated 15s hang", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(hang)) as client:
        with pytest.raises(httpx.TimeoutException):
            await fetch(client, "https://example.org/hang", timeout=0.1)


def test_emailrep_429_error_body_is_ignored() -> None:
    p = EmailrepProvider()
    assert p.parse_response(ctx(), 429, fixture("emailrep", "rate_limit.json"), "sha") == []
