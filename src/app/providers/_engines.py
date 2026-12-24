"""Shared provider engines (private module; never auto-registered)."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import shutil
import socket
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from app.dorks import dedupe_hits, dedupe_queries, filter_dedicated, generate_dorks, guess_hit_type
from app.http_client import fetch
from app.models import FieldResult

from .base_provider import BaseProvider, ProviderContext

SELECTORS_DIR = Path(__file__).resolve().parent / "selectors"
RULES_DIR = Path(__file__).resolve().parent / "rules"


def read_artifact(ctx: ProviderContext, sha: str | None) -> bytes:
    """Read archived bytes from disk; parsers never consume a live response body."""
    if not sha or ctx.raw_store is None:
        return b""
    return ctx.raw_store.read_bytes(sha) or b""


def clean_text(raw: str) -> str:
    """Normalize HTML entity soup and unicode lookalikes without guessing content."""
    unescaped = html.unescape(raw or "")
    normalized = unicodedata.normalize("NFKC", unescaped)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", normalized)).strip()


def safe_json(body: bytes | str) -> Any:
    """Parse JSON tolerating truncated payloads; never raise on malformed data."""
    text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
    text = text.strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Attempt to recover a single complete object from truncated JSON.
        depth = 0
        in_str = False
        escaped = False
        for idx, ch in enumerate(text):
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[: idx + 1])
                    except json.JSONDecodeError:
                        return {}
        return {}


class HttpJsonProvider(BaseProvider):
    """Fetch an HTTP artifact, archive it verbatim, then parse only from disk."""

    url_template: str = ""
    method: str = "GET"
    headers: dict[str, str] = {}
    timeout_kind: str = "dork"
    network: bool = True

    def build_url(self, ctx: ProviderContext) -> str:
        return self.url_template.format(
            value=quote(ctx.normalized_input, safe=""),
            local=quote(ctx.local_part or "", safe=""),
            domain=quote(ctx.domain or "", safe=""),
            digits=re.sub(r"\D", "", ctx.normalized_input),
            e164=quote(ctx.e164 or ctx.normalized_input, safe="+"),
        )

    async def fetch_artifact(
        self, ctx: ProviderContext, url: str, *, method: str | None = None
    ) -> tuple[int, bytes, str | None]:
        started = time.monotonic()
        if ctx.http_client is None:
            raise RuntimeError("HTTP client unavailable")
        resp = await fetch(
            ctx.http_client,
            url,
            method=method or self.method,
            headers=self.headers,
            timeout=self.settings.timeout_http(ctx)
            if hasattr(self.settings, "timeout_http")
            else self.settings.timeout_for(self.timeout_kind),
            state=None,
        )
        elapsed = time.monotonic() - started
        sha = self.capture(
            ctx,
            body=resp.content,
            headers=dict(resp.headers),
            status=resp.status_code,
            elapsed_s=elapsed,
            url=url,
            method=method or self.method,
        )
        return resp.status_code, resp.content, sha

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        url = self.build_url(ctx)
        status, _, sha = await self.fetch_artifact(ctx, url)
        # Parse exclusively from the archived raw bytes, never from resp.content.
        return self.parse_response(ctx, status, read_artifact(ctx, sha), sha)

    async def parse_artifact(self, ctx: ProviderContext, sha: str) -> list[FieldResult]:
        body = ctx.raw_store.read_bytes(sha) if ctx.raw_store else None
        sidecar = ctx.raw_store.read_sidecar(sha) if ctx.raw_store else None
        if body is None:
            return []
        status = int((sidecar or {}).get("status") or 200)
        return self.parse_response(ctx, status, body, sha)

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        raise NotImplementedError


class DorkProvider(HttpJsonProvider):
    """Search-engine dork provider with per-engine isolation and 2-page cap."""

    search_url: str = ""
    engine_name: str = ""
    max_pages: int = 2
    cost_units: float = 0.0
    tier: Literal["static", "tier1", "tier2", "tier3", "tier4"] = "tier3"
    half_life_bucket: str = "presence"
    half_life_days: float = 7.0

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        queries = generate_dorks(
            "phone" if ctx.e164 else "email", ctx.normalized_input, ctx.formats
        )
        queries = dedupe_queries(queries)[:6]
        all_hits: list[dict[str, Any]] = []
        for query in queries:
            for page in range(1, self.max_pages + 1):
                url = self.search_url.format(q=quote(query), page=page)
                status, _, sha = await self.fetch_artifact(ctx, url)
                if status >= 400:
                    break
                hits = self.parse_hits(ctx, status, read_artifact(ctx, sha), sha)
                for hit in hits:
                    hit["artifact_sha256"] = sha
                all_hits.extend(hits)
                if not hits:
                    break
        all_hits = filter_dedicated(dedupe_hits(all_hits))
        for hit in all_hits:
            hit["hit_type"] = hit.get("hit_type") or guess_hit_type(
                str(hit.get("title", "")), str(hit.get("url", ""))
            )
            hit["engine"] = self.engine_name
        return [
            self.make_field("dork_hits", all_hits, 55, artifact_sha256=ctx.artifact_sha256),
            self.make_field(
                "dork_hit_count", len(all_hits), 55, artifact_sha256=ctx.artifact_sha256
            ),
        ]

    def parse_hits(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[dict[str, Any]]:
        text = body.decode("utf-8", errors="replace")
        if "unusual traffic" in text.lower() or "captcha" in text.lower():
            return []
        hits: list[dict[str, Any]] = []
        for match in re.finditer(
            r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', text, re.S | re.I
        ):
            url = html.unescape(match.group(1))
            title = clean_text(match.group(2))[:200]
            if title:
                hits.append({"title": title, "url": url, "snippet": ""})
        return hits[:20]

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        hits = self.parse_hits(ctx, status, body, sha)
        return [self.make_field("dork_hits", hits, 55, artifact_sha256=sha)]


class ScrapeProvider(HttpJsonProvider):
    """Playwright scraper driven by an isolated YAML selector file."""

    selector_file: str = ""
    scrape: bool = True
    uses_playwright: bool = True
    tier: Literal["static", "tier1", "tier2", "tier3", "tier4"] = "tier2"
    timeout_kind: str = "playwright"

    def _selectors(self) -> dict[str, Any]:
        import yaml

        path = SELECTORS_DIR / self.selector_file
        if not path.is_file():
            return {}
        loaded: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return loaded

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        from app.http_client import playwright_fetch

        url = self.build_url(ctx)
        started = time.monotonic()
        cfg = self.settings
        content, status, headers, _ = await playwright_fetch(
            url,
            timeout=cfg.timeout_for("playwright"),
            profile_root=cfg.resolve_path(cfg.raw_dir) / "playwright",
            host=re.sub(r"[^a-z0-9.]", "", url.split("/")[2]),
            allow_images=bool(self._selectors().get("allow_images")),
        )
        sha = self.capture(
            ctx,
            body=content.encode("utf-8"),
            headers=headers,
            status=status,
            elapsed_s=time.monotonic() - started,
            url=url,
        )
        return self.parse_response(ctx, status, read_artifact(ctx, sha), sha)

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        selectors = self._selectors()
        text = body.decode("utf-8", errors="replace")
        low = text.lower()
        if (
            status >= 400
            or "captcha" in low
            or "access denied" in low
            or "enable javascript" in low
        ):
            return [self.make_field("scrape_status", "blocked", 0, artifact_sha256=sha)]
        fields: list[FieldResult] = []
        for key, spec in selectors.get("fields", {}).items():
            pattern = spec.get("regex") if isinstance(spec, dict) else None
            if not pattern:
                continue
            matches = [clean_text(m) for m in re.findall(pattern, text, re.I | re.S)]
            matches = [m for m in matches if m]
            if matches:
                fields.append(
                    self.make_field(
                        key, matches[:20], spec.get("confidence", 55), artifact_sha256=sha
                    )
                )
        fields.append(self.make_field("scrape_status", "ok", 40, artifact_sha256=sha))
        return fields


GREYLIST_CODES = frozenset({421, 450, 451})
ACCEPT_CODES = frozenset({250, 251})


def parse_smtp_transcript(text: str) -> tuple[list[int], bool]:
    """Pair C:/S: transcript lines and return (MAIL/RCPT reply codes, greylisted)."""
    codes: list[int] = []
    awaiting = False
    for line in text.splitlines():
        if line.startswith("C: "):
            cmd = line[3:].upper()
            awaiting = cmd.startswith("MAIL FROM:") or cmd.startswith("RCPT TO:")
        elif awaiting and line.startswith("S: "):
            m = re.match(r"^S:\s*(\d{3})", line)
            if m:
                codes.append(int(m.group(1)))
            awaiting = False
    greylisted = any(code in GREYLIST_CODES for code in codes)
    return codes, greylisted


class SmtpEngine(BaseProvider):
    """Raw SMTP probe with code-sequence capture, greylist retry, catch-all detection."""

    network: bool = True

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        import ssl

        import dns.exception
        import dns.resolver

        domain = ctx.domain
        email = ctx.normalized_email
        if not domain or not email:
            return []
        step_timeout = float(self.settings.timeout_for("smtp_step"))
        greylist_wait = float(self.settings.timeout_for("smtp_greylist_retry_seconds"))
        transcript: list[str] = []
        code_sequence: list[int] = []
        greylisted = False

        def smtp_step(sock: socket.socket, line: str | None = None) -> tuple[int, str]:
            if line is not None:
                sock.sendall((line + "\r\n").encode())
                transcript.append(f"C: {line}")
            data = b""
            sock.settimeout(step_timeout)
            while b"\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            reply = data.decode("utf-8", errors="replace").strip()
            transcript.append(f"S: {reply}")
            m = re.match(r"^(\d{3})", reply)
            return (int(m.group(1)) if m else 0), reply

        def connect(port: int) -> socket.socket:
            answers = dns.resolver.resolve(domain, "MX")
            _, exchange = min((int(r.preference), str(r.exchange).rstrip(".")) for r in answers)
            sock = socket.create_connection((exchange, port), timeout=step_timeout)
            smtp_step(sock)
            ehlo_code, ehlo_reply = smtp_step(sock, f"EHLO {self.settings.host}")
            if port == 587 and ehlo_code == 250 and "STARTTLS" in ehlo_reply.upper():
                tls_code, _ = smtp_step(sock, "STARTTLS")
                if tls_code == 220:
                    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=exchange)
                    smtp_step(sock, f"EHLO {self.settings.host}")
            return sock

        try:
            try:
                sock = connect(25)
            except (OSError, dns.exception.DNSException):
                sock = connect(587)  # STARTTLS-capable fallback
            code_sequence.append(smtp_step(sock, "MAIL FROM:<>")[0])
            target_code = smtp_step(sock, f"RCPT TO:<{email}>")[0]
            code_sequence.append(target_code)
            if target_code in GREYLIST_CODES:
                greylisted = True
                if greylist_wait > 0:
                    await asyncio.sleep(min(greylist_wait, 90.0))
                    code_sequence.append(smtp_step(sock, f"RCPT TO:<{email}>")[0])
            random_addr = f"{uuid.uuid4().hex[:12]}@{domain}"
            code_sequence.append(smtp_step(sock, f"RCPT TO:<{random_addr}>")[0])
            smtp_step(sock, "QUIT")
            sock.close()
        except (OSError, dns.exception.DNSException, TimeoutError) as exc:
            transcript.append(f"ERROR: {exc.__class__.__name__}")

        sha = self.capture(
            ctx,
            body="\n".join(transcript).encode("utf-8"),
            status=code_sequence[-1] if code_sequence else None,
            url=f"smtp://{domain}",
        )
        return self.parse_response(ctx, code_sequence, greylisted, sha)

    def parse_response(
        self, ctx: ProviderContext, codes: list[int], greylisted: bool, sha: str | None
    ) -> list[FieldResult]:
        # Last two codes are always the target's final RCPT reply and the random RCPT reply,
        # even when an extra greylist retry code precedes them.
        rcpt_random = codes[-1] if len(codes) >= 3 else None
        rcpt_target = codes[-2] if len(codes) >= 3 else (codes[1] if len(codes) >= 2 else None)
        catch_all = rcpt_target in ACCEPT_CODES and rcpt_random in ACCEPT_CODES
        deliverable = rcpt_target in ACCEPT_CODES and not catch_all
        if catch_all:
            status = "inconclusive"
        elif deliverable:
            status = "deliverable"
        elif rcpt_target in GREYLIST_CODES:
            status = "inconclusive"
        elif rcpt_target is not None:
            status = "undeliverable"
        else:
            status = "unknown"
        return [
            self.make_field(
                "smtp",
                {"code_sequence": codes, "greylisted": greylisted, "status": status},
                70,
                artifact_sha256=sha,
            ),
            self.make_field(
                "smtp_status",
                {"code_sequence": codes, "greylisted": greylisted, "status": status},
                70,
                artifact_sha256=sha,
            ),
            self.make_field("catch_all", catch_all, 75, artifact_sha256=sha),
        ]

    async def parse_artifact(self, ctx: ProviderContext, sha: str) -> list[FieldResult]:
        text = ctx.raw_store.read_text(sha) if ctx.raw_store else ""
        codes, greylisted = parse_smtp_transcript(text or "")
        return self.parse_response(ctx, codes, greylisted, sha)


class GenericJsonFieldProvider(HttpJsonProvider):
    """Extract declared JSON field paths from an archived HTTP response."""

    field_map: dict[str, str] = {}
    emit_confidence: int = 60
    wrap_key: str | None = None

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        if status >= 400 or not body:
            return []
        data = safe_json(body)
        if not isinstance(data, dict):
            return []
        extracted: dict[str, Any] = {}
        for out_key, path in self.field_map.items():
            cur: Any = data
            for part in path.split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur not in (None, "", [], {}):
                extracted[out_key] = cur
        if not extracted:
            return []
        if self.wrap_key:
            return [
                self.make_field(self.wrap_key, extracted, self.emit_confidence, artifact_sha256=sha)
            ]
        return [
            self.make_field(k, v, self.emit_confidence, artifact_sha256=sha)
            for k, v in extracted.items()
        ]


SECRET_VALUE_KEYS = frozenset(
    {"password", "passwd", "pass", "secret", "token", "api_key", "apikey", "pin"}
)


def redact_secret_value(value: Any, reveal: bool = False) -> str:
    """Hash a secret value by default; only reveal it with --reveal-secrets."""
    text = str(value)
    if reveal:
        return text[:256]
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"[redacted sha256:{digest}]"


class BreachApiProvider(HttpJsonProvider):
    """Normalize heterogeneous breach API payloads into breach_hits without plaintext secrets."""

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        if status >= 400 or not data:
            return []
        rows: list[Any] = []
        if isinstance(data, dict):
            for key in ("breaches", "data", "entries", "results", "found"):
                if isinstance(data.get(key), list):
                    rows = data[key]
                    break
            if not rows and data.get("name"):
                rows = [data]
        elif isinstance(data, list):
            rows = data
        hits: list[dict[str, Any]] = []
        for row in rows[:50]:
            if not isinstance(row, dict):
                continue
            leaked = row.get("leaked_fields") or row.get("fields") or row.get("data") or []
            if isinstance(leaked, dict):
                leaked = sorted(leaked.keys())
            if isinstance(leaked, str):
                leaked = [leaked]
            secret_container: dict[str, Any] = (
                row["data"] if isinstance(row.get("data"), dict) else row
            )
            secret_values = {
                str(k): redact_secret_value(v, ctx.reveal_secrets)
                for k, v in secret_container.items()
                if str(k).lower() in SECRET_VALUE_KEYS and v not in (None, "")
            }
            hit: dict[str, Any] = {
                "source": self.name,
                "breach": row.get("name") or row.get("database") or row.get("title") or "unknown",
                "date": row.get("BreachDate") or row.get("date") or row.get("created_at"),
                "leaked_fields": [str(f)[:60] for f in leaked][:30],
                "severity": row.get("severity"),
            }
            if secret_values:
                hit["secret_values"] = secret_values
            hits.append(hit)
        if not hits:
            return []
        return [self.make_field("breach_hits", hits, 75, artifact_sha256=sha, sensitive=True)]


class CommandToolProvider(BaseProvider):
    """Base for providers delegating to a locally installed CLI binary."""

    binary: str = ""
    args_template: list[str] = []
    network: bool = True

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if not shutil.which(self.binary):
            raise RuntimeError(f"{self.binary} not installed on PATH")
        args = [
            a.format(value=ctx.normalized_input, e164=ctx.e164 or ctx.normalized_input)
            for a in self.args_template
        ]
        proc = await asyncio.create_subprocess_exec(
            self.binary,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=self.settings.timeout_for(self.timeout_kind)
        )
        sha = self.capture(
            ctx,
            body=stdout + (b"\n" + stderr if stderr else b""),
            status=proc.returncode,
            url=f"{self.binary} {' '.join(args)}",
        )
        archived = read_artifact(ctx, sha).decode("utf-8", errors="replace")
        return self.parse_response(ctx, proc.returncode or 0, archived, sha)

    def parse_response(
        self, ctx: ProviderContext, status: int, stdout: str, sha: str | None
    ) -> list[FieldResult]:
        raise NotImplementedError

    async def parse_artifact(self, ctx: ProviderContext, sha: str) -> list[FieldResult]:
        text = read_artifact(ctx, sha).decode("utf-8", errors="replace")
        sidecar = ctx.raw_store.read_sidecar(sha) if ctx.raw_store else None
        status = int((sidecar or {}).get("status") or 0)
        return self.parse_response(ctx, status, text, sha)
