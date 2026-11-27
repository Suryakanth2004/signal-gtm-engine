"""Unit tests for HTTP signal probing, robots.txt compliance, and Retry-After handling."""

import httpx

from gtm_engine.signals import collect_domain_signals, strip_html


def test_strip_html_removes_scripts_and_tags() -> None:
    raw = "<html><head><style>body{}</style><script>alert(1)</script></head><body><h1>Hello &amp; Co</h1></body></html>"
    assert strip_html(raw) == "Hello & Co"


def test_collect_signals_detects_missing_trust_center_and_tisax() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("https://example-auto.de/robots.txt"):
            return httpx.Response(404)
        if request.url == httpx.URL("https://example-auto.de"):
            return httpx.Response(
                200,
                text="<html><body>We build software for German automotive OEMs and enterprise fleets.</body></html>",
            )
        return httpx.Response(404, text="Not Found")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        bundle = collect_domain_signals(
            "example-auto.de",
            client=client,
            industry_hint="Automotive SaaS",
            employee_count=140,
        )

    signal_types = {s.signal_type for s in bundle.signals}
    assert bundle.has_trust_center is False
    assert "MISSING_TRUST_CENTER" in signal_types
    assert "AUTOMOTIVE_TISAX_FIT" in signal_types
    assert "ENTERPRISE_SOC2_DEMAND" in signal_types
    assert "CORE_SMB_GROWTH_STAGE" in signal_types


def test_collect_signals_retries_on_429_respects_retry_after_and_detects_trust_center() -> None:
    attempts = {"homepage": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("https://trusted-eu.de/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.url == httpx.URL("https://trusted-eu.de"):
            attempts["homepage"] += 1
            if attempts["homepage"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(200, text="<html><body>B2B GDPR SaaS Platform</body></html>")
        if request.url == httpx.URL("https://trusted-eu.de/security"):
            return httpx.Response(200, text="<html><body>Security & ISO 27001 Trust Portal</body></html>")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        bundle = collect_domain_signals("trusted-eu.de", client=client)

    assert attempts["homepage"] == 2
    assert bundle.has_trust_center is True
    assert any(s.signal_type == "PUBLIC_TRUST_CENTER" for s in bundle.signals)


def test_collect_signals_respects_robots_txt_disallow() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("https://private-corp.de/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        raise AssertionError(f"Unexpected scrape of disallowed URL: {request.url}")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        bundle = collect_domain_signals("private-corp.de", client=client)

    assert any(s.signal_type == "ROBOTS_TXT_RESTRICTED" for s in bundle.signals)


def test_probe_rejects_homepage_redirect_and_soft_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("https://redirect-home.io/robots.txt"):
            return httpx.Response(404)
        if request.url == httpx.URL("https://redirect-home.io"):
            return httpx.Response(200, text="<html><body>Automotive compliance & security software</body></html>")
        if request.url == httpx.URL("https://redirect-home.io/security"):
            return httpx.Response(302, headers={"Location": "https://www.redirect-home.ai/"})
        if request.url == httpx.URL("https://www.redirect-home.ai/"):
            return httpx.Response(200, text="<html><body>Automotive compliance & security software</body></html>")
        if request.url == httpx.URL("https://trust.redirect-home.io"):
            return httpx.Response(
                200,
                text="<html><body>Oops! That page can't be found. Privacy & security policy.</body></html>",
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        bundle = collect_domain_signals("redirect-home.io", client=client)

    assert bundle.has_trust_center is False
    assert any(s.signal_type == "MISSING_TRUST_CENTER" for s in bundle.signals)
