"""Rate-limit-safe HTTP signal collector respecting robots.txt and Retry-After headers."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from urllib.robotparser import RobotFileParser

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

USER_AGENT = "SignalGTMEngine/0.1 (+https://github.com/signal-gtm-engine; B2B-compliance-research)"
MAX_RETRY_AFTER_SECONDS = 15.0

SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")

SIGNAL_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "AUTOMOTIVE_TISAX_FIT",
        ("automotive", "oem", "vda", "vehicle", "mobility", "dealership", "tier-1", "autonomous driving"),
        "Homepage references automotive/mobility ecosystem (potential TISAX trigger)",
    ),
    (
        "ENTERPRISE_SOC2_DEMAND",
        ("enterprise", "fortune 500", "global", "us market", "soc 2", "soc2", "single sign-on", "sso"),
        "Homepage targets enterprise buyers or mentions SOC 2 / enterprise security",
    ),
    (
        "REGULATED_DATA_EXPOSURE",
        ("banking", "fintech", "payments", "health", "ai platform", "procurement", "gdpr", "supply chain"),
        "Business handles sensitive B2B / regulated workflows in Europe (ISO 27001 / GDPR fit)",
    ),
)

TRUST_KEYWORDS = ("iso 27001", "iso27001", "soc 2", "soc2", "tisax", "trust center", "vanta", "secfix")


class RateLimitError(Exception):
    """Raised on HTTP 429 or 5xx responses, preserving any Retry-After delay."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse numeric Retry-After seconds header, capped for safe worker execution."""
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))


def _wait_with_retry_after(retry_state: RetryCallState) -> float:
    """Honor server Retry-After header when present; otherwise use exponential backoff + jitter."""
    outcome = retry_state.outcome
    if outcome and outcome.failed:
        exc = outcome.exception()
        if isinstance(exc, RateLimitError) and exc.retry_after is not None:
            return exc.retry_after
    fallback = wait_exponential_jitter(multiplier=0.5, max=8.0)
    return fallback(retry_state)


@dataclass(frozen=True)
class DetectedSignal:
    """Single observable intent signal tied to an account."""

    signal_type: str
    signal_source: str
    evidence: str


@dataclass
class SignalBundle:
    """Aggregated signal probe result for one domain."""

    domain: str
    has_trust_center: bool = False
    signals: list[DetectedSignal] = field(default_factory=list)
    homepage_excerpt: str = ""
    fetch_errors: list[str] = field(default_factory=list)


def strip_html(raw_html: str, max_chars: int = 1600) -> str:
    """Extract clean, bounded plain text from raw HTML."""
    no_scripts = SCRIPT_STYLE_RE.sub(" ", raw_html)
    text = HTML_TAG_RE.sub(" ", no_scripts)
    cleaned = WHITESPACE_RE.sub(" ", html.unescape(text)).strip()
    return cleaned[:max_chars]


@retry(
    retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError, RateLimitError)),
    wait=_wait_with_retry_after,
    stop=stop_after_attempt(3),
    reraise=True,
)
def fetch_url_with_retry(client: httpx.Client, url: str) -> httpx.Response:
    """GET a URL with automatic retry honoring Retry-After on 429 and jittered backoff on 5xx."""
    response = client.get(url, follow_redirects=True, timeout=6.0)
    if response.status_code == 429 or response.status_code >= 500:
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        raise RateLimitError(
            f"Transient HTTP {response.status_code} from {url}",
            retry_after=retry_after,
        )
    return response


def _load_robots_parser(client: httpx.Client, domain: str) -> RobotFileParser | None:
    """Fetch and parse robots.txt politely; return None if unavailable."""
    try:
        resp = client.get(f"https://{domain}/robots.txt", follow_redirects=True, timeout=4.0)
        if resp.status_code == 200 and resp.text.strip():
            parser = RobotFileParser()
            parser.parse(resp.text.splitlines())
            return parser
    except httpx.HTTPError:
        return None
    return None


def _is_allowed_by_robots(parser: RobotFileParser | None, url: str) -> bool:
    if parser is None:
        return True
    return parser.can_fetch(USER_AGENT, url)


SOFT_404_MARKERS = (
    "page not found",
    "page can't be found",
    "page can’t be found",
    "page cannot be found",
    "nothing was found",
    "error 404",
    "404 not found",
)


def _is_valid_trust_page(candidate: str, resp: httpx.Response, body_lower: str) -> bool:
    """Verify a 200 OK probe is an actual security/trust page, not a homepage redirect or soft-404."""
    if any(marker in body_lower for marker in SOFT_404_MARKERS):
        return False

    final_host = (resp.url.host or "").lower()
    final_path = resp.url.path.strip("/").lower()

    # If we probed /security and got bounced back to the root homepage (e.g. motork.io/security -> motork.ai/),
    # treat it as missing unless it landed on a dedicated trust/security subdomain.
    is_dedicated_subdomain = final_host.startswith(("trust.", "security."))
    if "/security" in candidate and not is_dedicated_subdomain and (not final_path or len(final_path) <= 2):
        return False

    strong_terms = (
        "iso 27001",
        "iso27001",
        "soc 2",
        "soc2",
        "tisax",
        "trust center",
        "trust portal",
        "security",
        "compliance",
    )
    return any(kw in body_lower for kw in strong_terms)


def _probe_trust_center(
    client: httpx.Client,
    domain: str,
    robots: RobotFileParser | None,
) -> tuple[bool, list[DetectedSignal]]:
    """Check common security/trust endpoints without failing the run on 404 or DNS miss."""
    signals: list[DetectedSignal] = []
    for candidate in (f"https://{domain}/security", f"https://trust.{domain}"):
        if candidate.startswith(f"https://{domain}/") and not _is_allowed_by_robots(robots, candidate):
            continue
        try:
            resp = fetch_url_with_retry(client, candidate)
            if resp.status_code == 200:
                body = strip_html(resp.text, max_chars=1200).lower()
                if _is_valid_trust_page(candidate, resp, body):
                    signals.append(
                        DetectedSignal(
                            signal_type="PUBLIC_TRUST_CENTER",
                            signal_source="http_probe",
                            evidence=f"GET {resp.url} returned 200 OK with security content",
                        )
                    )
                    return True, signals
        except (httpx.HTTPError, RateLimitError):
            continue

    signals.append(
        DetectedSignal(
            signal_type="MISSING_TRUST_CENTER",
            signal_source="http_probe",
            evidence=f"No public /security or trust.{domain} page detected",
        )
    )
    return False, signals


def collect_domain_signals(
    domain: str,
    *,
    client: httpx.Client | None = None,
    skip_http: bool = False,
    industry_hint: str | None = None,
    employee_count: int | None = None,
) -> SignalBundle:
    """Collect public HTTP + deterministic metadata signals for a normalized domain."""
    bundle = SignalBundle(domain=domain)

    hint = (industry_hint or "").lower()
    if any(kw in hint for kw in ("automotive", "robotics", "mobility")):
        bundle.signals.append(
            DetectedSignal(
                signal_type="AUTOMOTIVE_TISAX_FIT",
                signal_source="crm_metadata",
                evidence=f"Industry '{industry_hint}' operates in European automotive/OEM supply chain",
            )
        )
    if employee_count is not None and 50 <= employee_count <= 500:
        bundle.signals.append(
            DetectedSignal(
                signal_type="CORE_SMB_GROWTH_STAGE",
                signal_source="crm_metadata",
                evidence=f"Headcount ({employee_count}) falls inside sweet-spot audit readiness window (50-500)",
            )
        )

    if skip_http:
        return bundle

    headers = {"User-Agent": USER_AGENT}
    owns_client = client is None
    active_client = client or httpx.Client(headers=headers)

    try:
        robots = _load_robots_parser(active_client, domain)
        homepage_url = f"https://{domain}"
        if not _is_allowed_by_robots(robots, homepage_url):
            bundle.signals.append(
                DetectedSignal(
                    signal_type="ROBOTS_TXT_RESTRICTED",
                    signal_source="robots_txt",
                    evidence=f"Skipped HTTP probing per {domain}/robots.txt policy",
                )
            )
            return bundle

        homepage_resp = fetch_url_with_retry(active_client, homepage_url)
        if homepage_resp.status_code == 200:
            excerpt = strip_html(homepage_resp.text, max_chars=1600)
            bundle.homepage_excerpt = excerpt
            lowered = excerpt.lower()

            for signal_type, keywords, base_evidence in SIGNAL_RULES:
                matched = [kw for kw in keywords if kw in lowered]
                if matched:
                    bundle.signals.append(
                        DetectedSignal(
                            signal_type=signal_type,
                            signal_source="homepage_scan",
                            evidence=f"{base_evidence} (matched: {', '.join(matched[:3])})",
                        )
                    )

            cert_hits = [kw for kw in TRUST_KEYWORDS if kw in lowered]
            if cert_hits:
                bundle.signals.append(
                    DetectedSignal(
                        signal_type="EXISTING_COMPLIANCE_MENTION",
                        signal_source="homepage_scan",
                        evidence=f"Homepage mentions compliance terms: {', '.join(cert_hits[:4])}",
                    )
                )
        else:
            bundle.fetch_errors.append(f"Homepage HTTP {homepage_resp.status_code}")

        has_tc, tc_signals = _probe_trust_center(active_client, domain, robots)
        bundle.has_trust_center = has_tc
        bundle.signals.extend(tc_signals)
    finally:
        if owns_client:
            active_client.close()

    return bundle
