"""
Provider: email_static

Data source: Local strict syntax normalization and DNS queries (MX, TXT/SPF, DMARC, BIMI,
DKIM selector probes, autodiscover) via dnspython. No third-party HTTP APIs.

Terms / licensing: DNS is public protocol data; dnspython is ISC-licensed.

Rate limits: DNS resolver defaults; 8s timeout per query, bounded selector probes.

Confidence rationale: MX existence 90 (prior 0.88), SPF/DMARC/BIMI presence 85,
provider fingerprint 80, role/disposable/free classifications 80 (local tables, may lag).
"""

from __future__ import annotations

import re
from typing import Any

import dns.exception
import dns.resolver

from app.models import FieldResult

from .base_provider import BaseProvider, ProviderContext

EMAIL_RE = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
)
ROLE_LOCAL = frozenset(
    {
        "admin",
        "administrator",
        "info",
        "support",
        "sales",
        "contact",
        "help",
        "billing",
        "noreply",
        "no-reply",
        "postmaster",
        "webmaster",
        "abuse",
        "team",
        "hello",
        "office",
    }
)
FREE_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.co.uk",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "icloud.com",
        "me.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "mail.com",
        "yandex.com",
        "zoho.com",
        "gmx.com",
    }
)
DISPOSABLE_DOMAINS = frozenset(
    {
        "mailinator.com",
        "guerrillamail.com",
        "10minutemail.com",
        "tempmail.com",
        "yopmail.com",
        "dispostable.com",
        "trashmail.com",
        "temp-mail.org",
    }
)
DKIM_SELECTORS = ("selector1", "selector2", "google", "default", "mail", "s1", "s2")


def _txt_records(name: str, lifetime: float) -> list[str]:
    try:
        answers = dns.resolver.resolve(name, "TXT", lifetime=lifetime)
        return [
            "".join(part.decode("utf-8", errors="replace") for part in r.strings) for r in answers
        ]
    except (dns.exception.DNSException, OSError):
        return []


class EmailStaticProvider(BaseProvider):
    """Offline-ish static email matrix: syntax, DNS, and local heuristics."""

    name = "email_static"
    kind = "email"
    tier = "static"
    weight = 88
    reliability = 0.88
    cost_class = "free"
    network = True  # DNS only
    half_life_days = 180.0
    declared_fields = frozenset(
        {
            "syntax_valid",
            "normalized",
            "local_part",
            "domain",
            "plus_tag",
            "dot_trick",
            "googlemail_equiv",
            "role_account",
            "disposable",
            "free_provider",
            "mx",
            "mx_provider",
            "spf",
            "dmarc",
            "dkim_selectors_probed",
            "bimi",
            "autodiscover_present",
        }
    )

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        email = ctx.normalized_email or ctx.normalized_input.strip().lower()
        if not EMAIL_RE.match(email):
            return [self.make_field("syntax_valid", False, 95)]
        local, domain = email.rsplit("@", 1)
        timeout = self.settings.http_timeout
        fields: list[FieldResult] = [
            self.make_field("syntax_valid", True, 95),
            self.make_field("normalized", email, 95),
            self.make_field("local_part", local, 95),
            self.make_field("domain", domain, 95),
            self.make_field("plus_tag", local.split("+", 1)[1] if "+" in local else None, 90),
            self.make_field(
                "dot_trick", "." in local and domain in ("gmail.com", "googlemail.com"), 80
            ),
            self.make_field("googlemail_equiv", email.replace("@googlemail.com", "@gmail.com"), 85),
            self.make_field("role_account", local.split("+", 1)[0] in ROLE_LOCAL, 80),
            self.make_field("disposable", domain in DISPOSABLE_DOMAINS, 85),
            self.make_field("free_provider", domain in FREE_DOMAINS, 85),
        ]

        mx: list[dict[str, Any]] = []
        null_mx = False
        try:
            answers = dns.resolver.resolve(domain, "MX", lifetime=timeout)
            for r in answers:
                exchange = str(r.exchange).rstrip(".")
                if not exchange:
                    null_mx = True  # RFC 7505 null MX: domain explicitly does not accept mail
                    continue
                mx.append({"preference": int(r.preference), "exchange": exchange})
            mx.sort(key=lambda r: r["preference"])
        except (dns.exception.DNSException, OSError):
            pass
        fields.append(self.make_field("mx", mx, 90))
        top = mx[0]["exchange"].lower() if mx else ""
        if "google" in top or "gmail" in top:
            fingerprint = "Google Workspace"
        elif "outlook" in top or "microsoft" in top or "office365" in top:
            fingerprint = "Microsoft 365"
        elif "proton" in top:
            fingerprint = "Proton"
        elif "mimecast" in top or "proofpoint" in top or "barracuda" in top:
            fingerprint = "Hosted filtering"
        elif mx:
            fingerprint = "Self-hosted / other"
        elif null_mx:
            fingerprint = "No MX (null MX)"
        else:
            fingerprint = "No MX"
        fields.append(self.make_field("mx_provider", fingerprint, 80))

        spf_txt = [t for t in _txt_records(domain, timeout) if t.lower().startswith("v=spf1")]
        dmarc_txt = [
            t for t in _txt_records(f"_dmarc.{domain}", timeout) if t.lower().startswith("v=dmarc1")
        ]
        bimi_txt = [
            t for t in _txt_records(f"_bimi.{domain}", timeout) if t.lower().startswith("v=bimi1")
        ]
        fields.append(
            self.make_field("spf", {"present": bool(spf_txt), "records": spf_txt[:3]}, 85)
        )
        fields.append(
            self.make_field("dmarc", {"present": bool(dmarc_txt), "records": dmarc_txt[:3]}, 85)
        )
        fields.append(
            self.make_field("bimi", {"present": bool(bimi_txt), "records": bimi_txt[:2]}, 85)
        )

        probed: list[str] = []
        for selector in DKIM_SELECTORS:
            records = _txt_records(f"{selector}._domainkey.{domain}", timeout)
            if any(
                "v=dkim1" in r.lower() and re.search(r"p=\s*[A-Za-z0-9+/=]", r) for r in records
            ):
                probed.append(selector)
        fields.append(self.make_field("dkim_selectors_probed", probed, 80))
        try:
            dns.resolver.resolve(f"autodiscover.{domain}", "A", lifetime=timeout)
            autodiscover = True
        except (dns.exception.DNSException, OSError):
            autodiscover = False
        fields.append(self.make_field("autodiscover_present", autodiscover, 75))
        return fields
