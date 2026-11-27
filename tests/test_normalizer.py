"""Unit tests for domain, email, territory, and buying-committee normalization."""

import pytest

from gtm_engine.normalizer import (
    assign_territory,
    classify_buying_committee,
    normalize_domain,
    normalize_email,
)


@pytest.mark.parametrize(
    ("raw_input", "expected"),
    [
        ("https://www.tacto.ai/", "tacto.ai"),
        ("http://tacto.ai?utm_source=linkedin", "tacto.ai"),
        ("WWW.PARLOA.COM/de/", "parloa.com"),
        ("https://app.mews.com/login", "mews.com"),
        ("yokoy.ai/security?ref=crunchbase", "yokoy.ai"),
        ("  wayve.ai  ", "wayve.ai"),
    ],
)
def test_normalize_domain_variants(raw_input: str, expected: str) -> None:
    assert normalize_domain(raw_input) == expected


@pytest.mark.parametrize("bad_input", ["", "   ", "notadomain", "https://localhost"])
def test_normalize_domain_rejects_invalid(bad_input: str) -> None:
    with pytest.raises(ValueError):
        normalize_domain(bad_input)


def test_normalize_email() -> None:
    assert normalize_email("  Security-Lead@Tacto.AI ") == "security-lead@tacto.ai"
    with pytest.raises(ValueError):
        normalize_email("invalid-email")


def test_classify_buying_committee() -> None:
    assert classify_buying_committee("Head of Information Security") == "Security Lead"
    assert classify_buying_committee("CISO") == "Security Lead"
    assert classify_buying_committee("CTO & Co-Founder") == "Economic Buyer"
    assert classify_buying_committee("VP of Engineering") == "Economic Buyer"
    assert classify_buying_committee("Director of IT") == "Champion"
    assert classify_buying_committee("Software Engineer") == "Evaluator"


def test_assign_territory() -> None:
    assert assign_territory("de") == ("DACH", "DACH_AE_Team")
    assert assign_territory("CH") == ("DACH", "DACH_AE_Team")
    assert assign_territory("FR") == ("EU", "EU_AE_Team")
    assert assign_territory("GB") == ("UK", "UK_AE_Team")
    assert assign_territory("US") == ("ROW", "Global_AE_Team")
