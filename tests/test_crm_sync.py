"""Unit tests for the HubSpot CRM v3 write-back adapter."""

import httpx

from gtm_engine.crm_sync import DryRunCRMAdapter, HubSpotCRMAdapter


def test_hubspot_adapter_updates_existing_company_and_creates_new() -> None:
    requests_seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append((request.method, request.url.path))
        if request.url.path == "/crm/v3/objects/companies/search":
            body = request.read().decode("utf-8")
            if "tacto.ai" in body:
                return httpx.Response(200, json={"results": [{"id": "hs-101"}]})
            return httpx.Response(200, json={"results": []})
        if request.url.path == "/crm/v3/objects/companies/hs-101" and request.method == "PATCH":
            return httpx.Response(200, json={"id": "hs-101"})
        if request.url.path == "/crm/v3/objects/companies" and request.method == "POST":
            return httpx.Response(201, json={"id": "hs-202"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        adapter = HubSpotCRMAdapter("pat-test-token", client=client)

        res_existing = adapter.sync_account(
            {
                "company_name": "Tacto",
                "domain": "tacto.ai",
                "country_code": "DE",
                "industry": "Industrial Procurement SaaS",
                "employee_count": 125,
                "urgency_tier": "WARM",
                "icp_score": 72,
                "assigned_rep": "DACH_AE_Team",
                "recommended_frameworks": ["ISO 27001", "GDPR"],
                "has_trust_center": True,
                "why_now_summary": "Scaling across DACH manufacturing.",
            }
        )
        res_new = adapter.sync_account(
            {
                "company_name": "Wayve",
                "domain": "wayve.ai",
                "country_code": "GB",
                "industry": "Automotive AI",
                "employee_count": 330,
                "urgency_tier": "HOT",
                "icp_score": 91,
                "assigned_rep": "UK_AE_Team",
                "recommended_frameworks": ["ISO 27001", "TISAX"],
                "has_trust_center": False,
                "why_now_summary": "Automotive AI without public trust center.",
            }
        )

    assert res_existing == {"action": "updated", "crm_id": "hs-101", "domain": "tacto.ai"}
    assert res_new == {"action": "created", "crm_id": "hs-202", "domain": "wayve.ai"}
    assert ("PATCH", "/crm/v3/objects/companies/hs-101") in requests_seen
    assert ("POST", "/crm/v3/objects/companies") in requests_seen


def test_dry_run_crm_adapter_writes_payloads_json(tmp_path) -> None:
    adapter = DryRunCRMAdapter(tmp_path)
    result = adapter.sync_account(
        {
            "company_name": "Partly",
            "domain": "partly.com",
            "country_code": "GB",
            "industry": "Automotive Parts SaaS",
            "employee_count": 110,
            "urgency_tier": "HOT",
            "icp_score": 90,
            "assigned_rep": "UK_AE_Team",
            "recommended_frameworks": ["ISO 27001", "TISAX"],
            "has_trust_center": False,
            "why_now_summary": "Automotive data SaaS missing security page.",
        }
    )
    adapter.flush()

    assert result["action"] == "dry_run_queued"
    assert (tmp_path / "crm_sync_payloads.json").exists()
