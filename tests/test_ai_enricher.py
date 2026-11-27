"""Unit tests for Claude API structured output enrichment and offline dry-run mode."""

from types import SimpleNamespace

from gtm_engine.ai_enricher import HAIKU_MODEL, SONNET_MODEL, enrich_account_with_claude, select_model


class FakeMessagesResource:
    def __init__(self, json_payload: str) -> None:
        self.json_payload = json_payload
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(text=self.json_payload)],
            usage=SimpleNamespace(input_tokens=420, output_tokens=180),
        )


class FakeAnthropicClient:
    def __init__(self, json_payload: str) -> None:
        self.messages = FakeMessagesResource(json_payload)


def test_select_model_tiers_dach_priority_to_sonnet() -> None:
    dach_hot = {
        "assigned_region": "DACH",
        "employee_count": 120,
        "signals": [{"signal_type": "MISSING_TRUST_CENTER"}],
    }
    routine = {
        "assigned_region": "EU",
        "employee_count": 450,
        "signals": [{"signal_type": "CORE_SMB_GROWTH_STAGE"}],
    }
    assert select_model(dach_hot) == SONNET_MODEL
    assert select_model(routine) == HAIKU_MODEL


def test_enrich_account_with_mocked_claude_client() -> None:
    sample_response = """{
      "icp_fit_score": 88,
      "urgency_tier": "HOT",
      "recommended_frameworks": ["ISO 27001", "TISAX"],
      "target_buying_committee": ["Head of Information Security (Security Lead)", "CTO (Economic Buyer)"],
      "why_now_summary": "125-person German industrial SaaS without a public trust center.",
      "bdr_opener": "Hi Lukas, saw Tacto scaling across DACH manufacturing without a public security portal yet."
    }"""
    fake_client = FakeAnthropicClient(sample_response)
    payload = {
        "company_name": "Tacto",
        "domain": "tacto.ai",
        "country_code": "DE",
        "employee_count": 125,
        "assigned_region": "DACH",
        "signals": [{"signal_type": "MISSING_TRUST_CENTER", "evidence": "No /security page"}],
    }

    brief, model_used, cost_usd = enrich_account_with_claude(payload, client=fake_client)

    assert model_used == SONNET_MODEL
    assert brief.icp_fit_score == 88
    assert brief.urgency_tier == "HOT"
    assert "TISAX" in brief.recommended_frameworks
    assert cost_usd > 0
    # Verify SDK 2.x constraint: no temperature/top_p passed, output_config used
    sent_kwargs = fake_client.messages.calls[0]
    assert "temperature" not in sent_kwargs
    assert sent_kwargs["output_config"]["format"]["type"] == "json_schema"


def test_dry_run_separates_hot_warm_and_nurture_tiers() -> None:
    hot_account = {
        "company_name": "Wayve",
        "domain": "wayve.ai",
        "country_code": "GB",
        "industry": "Automotive Autonomous AI",
        "employee_count": 320,
        "has_trust_center": False,
        "contacts": [{"job_title": "VP Engineering", "committee_role": "Economic Buyer"}],
        "signals": [
            {"signal_type": "AUTOMOTIVE_TISAX_FIT", "evidence": "Automotive OEM AI"},
            {"signal_type": "MISSING_TRUST_CENTER", "evidence": "No /security page"},
        ],
    }
    warm_account = {
        "company_name": "Tacto",
        "domain": "tacto.ai",
        "country_code": "DE",
        "industry": "Industrial Procurement SaaS",
        "employee_count": 125,
        "has_trust_center": True,
        "contacts": [],
        "signals": [
            {"signal_type": "PUBLIC_TRUST_CENTER", "evidence": "trust.tacto.ai returned 200"},
            {"signal_type": "REGULATED_DATA_EXPOSURE", "evidence": "Procurement workflows"},
        ],
    }
    nurture_account = {
        "company_name": "Celonis",
        "domain": "celonis.com",
        "country_code": "DE",
        "industry": "Process Mining SaaS",
        "employee_count": 3000,
        "has_trust_center": True,
        "contacts": [],
        "signals": [
            {"signal_type": "PUBLIC_TRUST_CENTER", "evidence": "Trust portal live"},
            {"signal_type": "EXISTING_COMPLIANCE_MENTION", "evidence": "ISO 27001 listed"},
        ],
    }

    hot_brief, model_used, cost_usd = enrich_account_with_claude(hot_account, dry_run=True)
    warm_brief, _, _ = enrich_account_with_claude(warm_account, dry_run=True)
    nurture_brief, _, _ = enrich_account_with_claude(nurture_account, dry_run=True)

    assert model_used == "dry-run-heuristic"
    assert cost_usd == 0.0
    assert hot_brief.urgency_tier == "HOT"
    assert hot_brief.icp_fit_score >= 80
    assert warm_brief.urgency_tier == "WARM"
    assert 55 <= warm_brief.icp_fit_score < 80
    assert nurture_brief.urgency_tier == "NURTURE"
    assert nurture_brief.icp_fit_score < 55
    assert "TISAX" in hot_brief.recommended_frameworks
