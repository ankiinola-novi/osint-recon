"""Evasion and hygiene: rotating UAs, sticky sessions, cookie jars, backoff, proxies."""

from __future__ import annotations

import asyncio
import email.utils
import hashlib
import http.cookiejar
import random
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

USER_AGENTS: tuple[str, ...] = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/129.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/129.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:131.0) Gecko/20100101 Firefox/131.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.6; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 OPR/114.0.0.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36 OPR/113.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Brave Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "CriOS/131.0.0.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (compatible; DuckDuckBot-Https/1.1; https://duckduckgo.com/duckduckbot)",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Vivaldi/6.9",
    "curl/8.9.1",
)


def parse_retry_after(value: str | None) -> float | None:
    """Parse Retry-After seconds or HTTP-date; return delay in seconds."""
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        parsed = email.utils.parsedate_to_datetime(value.strip())
        if parsed is None:
            return None
        return max(0.0, parsed.timestamp() - time.time())


class EvasionState:
    """Per-host sticky UA (10 min) and in-memory cookie jars."""

    def __init__(self, sticky_seconds: int = 600) -> None:
        self.sticky_seconds = sticky_seconds
        self._ua: dict[str, tuple[str, float]] = {}
        self._jars: dict[str, http.cookiejar.CookieJar] = {}
        self._lock = asyncio.Lock()

    async def user_agent_for(self, host: str) -> str:
        async with self._lock:
            cached = self._ua.get(host)
            if cached and cached[1] > time.time():
                return cached[0]
            ua = random.choice(USER_AGENTS)
            self._ua[host] = (ua, time.time() + self.sticky_seconds)
            return ua

    async def cookie_jar_for(self, host: str) -> http.cookiejar.CookieJar:
        async with self._lock:
            return self._jars.setdefault(host, http.cookiejar.CookieJar())

    async def store_cookies(self, host: str, cookies: httpx.Cookies) -> None:
        if not cookies:
            return
        jar = await self.cookie_jar_for(host)
        # Populate jar with simple domain cookies from the response.
        for name, value in cookies.items():
            jar.set_cookie(
                http.cookiejar.Cookie(
                    version=0,
                    name=name,
                    value=value,
                    port=None,
                    port_specified=False,
                    domain=host,
                    domain_specified=True,
                    domain_initial_dot=False,
                    path="/",
                    path_specified=True,
                    secure=True,
                    expires=None,
                    discard=True,
                    comment=None,
                    comment_url=None,
                    rest={},
                    rfc2109=False,
                )
            )

    def cookie_header(self, host: str) -> str:
        jar = self._jars.get(host)
        if not jar:
            return ""
        return "; ".join(f"{c.name}={c.value}" for c in jar)


EVASION = EvasionState()


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential_jitter(multiplier=0.3, max=4.0),
    retry=retry_if_exception_type((httpx.TimeoutException, httpx.TransportError)),
    reraise=True,
)
async def fetch(
    client: httpx.AsyncClient,
    url: str,
    *,
    method: str = "GET",
    timeout: float = 8.0,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    state: EvasionState | None = None,
    max_429_attempts: int = 2,
) -> httpx.Response:
    """Perform a request with sticky UA, cookie jar, and Retry-After-aware backoff."""
    state = state or EVASION
    host = urlparse(url).netloc
    ua = await state.user_agent_for(host)
    base_headers: dict[str, str] = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    cookie = state.cookie_header(host)
    if cookie:
        base_headers["Cookie"] = cookie
    if headers:
        base_headers.update(headers)

    for attempt in range(max_429_attempts):
        resp = await client.request(
            method,
            url,
            headers=base_headers,
            params=params,
            json=json_body,
            timeout=timeout,
        )
        await state.store_cookies(host, resp.cookies)
        if resp.status_code in (429, 503) and attempt < max_429_attempts - 1:
            delay = parse_retry_after(resp.headers.get("retry-after"))
            await asyncio.sleep(min(delay if delay is not None else 1.0 + random.random(), 15.0))
            continue
        return resp
    raise httpx.TransportError("unreachable")


def proxy_for(provider: str, config: Any) -> str | None:
    """Return the configured proxy URL for a provider if opted in."""
    if config.proxy.enabled and provider in config.proxy.providers:
        return str(config.proxy.url)
    return None


async def playwright_fetch(
    url: str,
    *,
    timeout: float = 20.0,
    profile_root: Path,
    host: str,
    allow_images: bool = False,
) -> tuple[str, int, dict[str, str], str]:
    """Load a page with a persistent per-host context and automation flags disabled."""
    from playwright.async_api import async_playwright

    profile = profile_root / hashlib.sha256(host.encode()).hexdigest()[:16]
    profile.mkdir(parents=True, exist_ok=True)
    ua = await EVASION.user_agent_for(host)
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=True,
            user_agent=ua,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            ignore_default_args=["--enable-automation"],
            viewport={"width": 1366, "height": 900},
        )
        try:
            page = await context.new_page()
            block = {"image", "font", "media"} if not allow_images else {"media"}
            await page.route(
                "**/*",
                lambda route: (
                    route.abort() if route.request.resource_type in block else route.continue_()
                ),
            )
            response = await page.goto(
                url, timeout=int(timeout * 1000), wait_until="domcontentloaded"
            )
            content = await page.content()
            status = response.status if response else 0
            headers = dict(response.headers) if response else {}
            return content, status, headers, page.url
        finally:
            await context.close()
