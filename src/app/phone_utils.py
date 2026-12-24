"""Phone normalization and format-variant generation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import phonenumbers
from phonenumbers import PhoneNumber

DATA_DIR = Path(__file__).resolve().parent / "data"
PK_PREFIX_TABLE = DATA_DIR / "pk_prefixes.json"


def load_pk_prefixes() -> dict[str, dict[str, object]]:
    """Load shipped Pakistani prefix allocation table."""
    return cast(
        dict[str, dict[str, object]], json.loads(PK_PREFIX_TABLE.read_text(encoding="utf-8"))
    )


def normalize_phone(raw: str, default_region: str = "PK") -> tuple[str, PhoneNumber]:
    """Strip formatting, convert 03xx/00 forms, validate parse, return (E.164, parsed)."""
    cleaned = raw.strip()
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    if not digits:
        raise ValueError("No digits found in phone number")

    international = cleaned.startswith("+") or cleaned.startswith("00")
    if cleaned.startswith("00"):
        digits = digits[2:]

    if not international and len(digits) == 10 and digits.startswith("03"):
        candidate = "+92" + digits[1:]
    elif international:
        candidate = "+" + digits
    else:
        candidate = digits

    region: str | None = None if candidate.startswith("+") else default_region
    try:
        parsed = phonenumbers.parse(candidate, region)
    except phonenumbers.NumberParseException as exc:
        raise ValueError(f"Could not parse phone number: {exc}") from exc

    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164), parsed


def format_variants(e164: str, parsed: PhoneNumber) -> dict[str, str]:
    """Generate canonical format variants for dorking and display."""
    digits = e164.lstrip("+")
    cc = str(parsed.country_code or "")
    national = str(parsed.national_number)
    local = ("0" + national) if cc == "92" and national.startswith("3") else national
    return {
        "e164": e164,
        "local": local,
        "international": "+" + digits,
        "0092": "00" + digits,
        "dashed": f"+{cc}-{national[:3]}-{national[3:7]}-{national[7:]}"
        if len(national) >= 7
        else e164,
        "spaced": f"+{cc} {national[:3]} {national[3:7]} {national[7:]}"
        if len(national) >= 7
        else e164,
        "unspaced": digits,
        "tel_uri": f"tel:{e164}",
    }


def neighbor_range(parsed: PhoneNumber, count: int = 5) -> list[str]:
    """Return adjacent numbers in the same subscriber block (sample 5)."""
    cc = parsed.country_code or 92
    national = str(parsed.national_number)
    try:
        base = int(national)
    except ValueError:
        return []
    block = (base // 10) * 10
    neighbors = [block + offset for offset in range(count)]
    return [
        f"+{cc}{str(n).zfill(len(national))}"
        for n in neighbors
        if str(n).startswith("3") or cc != 92
    ]
