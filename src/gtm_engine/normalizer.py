"""Domain, email, territory, and buying-committee normalization helpers."""

from __future__ import annotations

import re
from urllib.parse import urlparse

STRIPPABLE_SUBDOMAINS = ("www.", "app.", "portal.", "m.")

DACH_COUNTRIES = {"DE", "AT", "CH"}
EU_COUNTRIES = {
    "FR", "NL", "BE", "LU", "ES", "IT", "PT", "IE",
    "SE", "DK", "FI", "NO", "PL", "CZ", "EE", "LT", "LV",
}
UK_COUNTRIES = {"GB", "UK"}


def normalize_domain(raw_value: str) -> str:
    """Canonicalize a messy URL or domain string into a clean root-like hostname.

    Examples:
        "https://www.tacto.ai/en?utm_source=x" -> "tacto.ai"
        "WWW.PARLOA.COM/de/"                   -> "parloa.com"
        "https://app.mews.com/login"           -> "mews.com"
    """
    cleaned = (raw_value or "").strip().lower()
    if not cleaned:
        raise ValueError("Domain cannot be empty")

    # Ensure urlparse treats the string as having a network location (netloc)
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").strip().rstrip(".")
    if not host or "." not in host:
        raise ValueError(f"Invalid domain value: {raw_value!r}")

    for prefix in STRIPPABLE_SUBDOMAINS:
        if host.startswith(prefix) and host.count(".") >= 2:
            host = host[len(prefix):]
            break

    return host


def normalize_email(raw_email: str) -> str:
    """Lowercase and validate a contact email address."""
    cleaned = (raw_email or "").strip().lower()
    if "@" not in cleaned or "." not in cleaned.split("@", 1)[1]:
        raise ValueError(f"Invalid email address: {raw_email!r}")
    return cleaned


SECURITY_PATTERN = re.compile(
    r"\b(ciso|security|infosec|secops|compliance|privacy|dpo|risk|trust)\b"
)
ECONOMIC_BUYER_PATTERN = re.compile(
    r"\b(ceo|cfo|cto|coo|chief|vp|vice president|founder|co-founder|managing director|legal)\b"
)
CHAMPION_PATTERN = re.compile(r"\b(head of|director|lead|manager)\b")


def classify_buying_committee(job_title: str | None) -> str:
    """Map an unstructured job title into a B2B SaaS compliance buying-committee role."""
    title = (job_title or "").lower()

    if SECURITY_PATTERN.search(title):
        return "Security Lead"
    if ECONOMIC_BUYER_PATTERN.search(title):
        return "Economic Buyer"
    if CHAMPION_PATTERN.search(title):
        return "Champion"
    return "Evaluator"


def assign_territory(country_code: str | None) -> tuple[str, str]:
    """Return (region_name, assigned_rep) from an ISO country code."""
    code = (country_code or "").strip().upper()
    if code in DACH_COUNTRIES:
        return "DACH", "DACH_AE_Team"
    if code in UK_COUNTRIES:
        return "UK", "UK_AE_Team"
    if code in EU_COUNTRIES:
        return "EU", "EU_AE_Team"
    return "ROW", "Global_AE_Team"
