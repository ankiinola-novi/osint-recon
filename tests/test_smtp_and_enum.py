"""SMTP catch-all/greylist and account-enum soft-404 baseline tests."""

import re
from pathlib import Path

from app.config import Settings
from app.providers.account_enum import AccountEnumProvider, AccountRule
from app.providers.base_provider import ProviderContext
from app.providers.smtp_deep import SmtpDeepProvider

FIXTURES = Path(__file__).parent / "fixtures"


def _ctx() -> ProviderContext:
    return ProviderContext(
        normalized_input="ayesha@example.com",
        config=Settings(),
        normalized_email="ayesha@example.com",
        local_part="ayesha",
        domain="example.com",
    )


def _rcpt_codes(path: str) -> list[int]:
    """Extract numeric codes following MAIL FROM and RCPT TO commands."""
    text = (FIXTURES / "smtp_deep" / path).read_text()
    codes: list[int] = []
    armed = False
    for line in text.splitlines():
        if line.startswith("C: MAIL FROM:") or line.startswith("C: RCPT TO:"):
            armed = True
            continue
        if armed and (m := re.match(r"^S:\s*(\d{3})", line)):
            codes.append(int(m.group(1)))
            armed = False
    return codes


def test_catch_all_smtp_is_inconclusive() -> None:
    p = SmtpDeepProvider()
    codes = _rcpt_codes("catch_all.txt")
    fields = {f.key: f.value for f in p.parse_response(_ctx(), codes, False, "sha")}
    assert fields["catch_all"] is True
    assert fields["smtp"]["status"] == "inconclusive"
    assert fields["smtp"]["code_sequence"] == [250, 250, 250]


def test_greylist_code_sequence() -> None:
    p = SmtpDeepProvider()
    codes = _rcpt_codes("greylist.txt")
    fields = {f.key: f.value for f in p.parse_response(_ctx(), codes, True, "sha")}
    assert fields["smtp"]["greylisted"] is True
    assert fields["smtp"]["code_sequence"] == [250, 450, 550]
    assert fields["catch_all"] is False


def test_soft404_baseline_collision_is_absent() -> None:
    p = AccountEnumProvider()
    rule = AccountRule(
        site="github", url="https://github.com/{email_local}", soft404="hash_compare"
    )
    baseline = (FIXTURES / "account_enum" / "soft404_baseline.html").read_bytes()
    hit = (FIXTURES / "account_enum" / "soft404_hit.html").read_bytes()
    assert baseline == hit
    # Simulate distinct SHAs: identical baseline SHA means generic 200 soft-404.
    import hashlib

    sha_baseline = hashlib.sha256(baseline).hexdigest()
    verdict = p._evaluate(rule, 200, hit.decode(), {}, sha_baseline, sha_baseline)
    assert verdict is False
    verdict_unknown = p._evaluate(rule, 200, hit.decode(), {}, "different", None)
    assert verdict_unknown == "unknown"
