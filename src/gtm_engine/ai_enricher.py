"""Claude API enrichment agent with calibrated ICP scoring and offline dry-run fallback."""

from __future__ import annotations

import json
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, Field

HAIKU_MODEL = "claude-haiku-5-5"
SONNET_MODEL = "claude-sonnet-5-5"

# Estimated USD per 1M tokens for run-level cost telemetry
ESTIMATED_PRICING_PER_M: dict[str, tuple[float, float]] = {
    HAIKU_MODEL: (1.00, 5.00),
    SONNET_MODEL: (3.00, 15.00),
}


class AccountBrief(BaseModel):
    """Structured GTM intelligence output validated via Pydantic."""

    icp_fit_score: int = Field(ge=0, le=100)
    urgency_tier: Literal["HOT", "WARM", "NURTURE"]
    recommended_frameworks: list[str] = Field(min_length=1)
    target_buying_committee: list[str] = Field(min_length=1)
    why_now_summary: str = Field(min_length=10)
    bdr_opener: str = Field(min_length=10)


BRIEF_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "icp_fit_score": {"type": "integer"},
        "urgency_tier": {"type": "string", "enum": ["HOT", "WARM", "NURTURE"]},
        "recommended_frameworks": {"type": "array", "items": {"type": "string"}},
        "target_buying_committee": {"type": "array", "items": {"type": "string"}},
        "why_now_summary": {"type": "string"},
        "bdr_opener": {"type": "string"},
    },
    "required": [
        "icp_fit_score",
        "urgency_tier",
        "recommended_frameworks",
        "target_buying_committee",
        "why_now_summary",
        "bdr_opener",
    ],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "You are a B2B GTM intelligence analyst for a European security compliance automation platform "
    "(ISO 27001, SOC 2, TISAX, GDPR). Score accounts strictly from the provided company metadata, "
    "contacts, and verified signals. Never invent certifications, funding rounds, or unverified claims.\n\n"
    "Use calibrated scoring tiers so reps can prioritize ruthlessly:\n"
    "- HOT (80-100): European SMB/mid-market (30-500 employees) WITH no public trust center "
    "(has_trust_center=false) AND at least one active compliance trigger (automotive/TISAX, enterprise "
    "SOC 2 demand, or regulated workflows).\n"
    "- WARM (55-79): Good ICP fit that either already exposes a public trust center (expansion/renewal "
    "angle) OR is larger mid-market (501-1200 employees) missing a trust center.\n"
    "- NURTURE (0-54): Enterprise >1200 employees with mature compliance posture or weak buying signals.\n"
    "Keep the BDR opener concise (2-3 sentences), grounded in observed signals, and ready to send."
)


def select_model(account_payload: dict[str, Any]) -> str:
    """Use cost-effective Haiku for routine triage and Sonnet for high-priority DACH accounts."""
    region = account_payload.get("assigned_region")
    employee_count = account_payload.get("employee_count") or 0
    signal_types = {s["signal_type"] for s in account_payload.get("signals", [])}

    is_priority = (
        region == "DACH"
        and 50 <= employee_count <= 600
        and ("MISSING_TRUST_CENTER" in signal_types or "AUTOMOTIVE_TISAX_FIT" in signal_types)
    )
    return SONNET_MODEL if is_priority else HAIKU_MODEL


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate Anthropic token spend in USD."""
    in_rate, out_rate = ESTIMATED_PRICING_PER_M.get(model, (3.00, 15.00))
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)


def generate_mock_brief(account_payload: dict[str, Any]) -> tuple[AccountBrief, str, float]:
    """Deterministic calibrated offline brief generator for --dry-run and CI smoke tests."""
    company = account_payload["company_name"]
    country = account_payload.get("country_code") or "EU"
    employees = account_payload.get("employee_count") or 100
    has_trust_center = bool(account_payload.get("has_trust_center"))
    signal_types = {s["signal_type"] for s in account_payload.get("signals", [])}

    # Base score + calibrated adjustments so HOT (~25-35%), WARM (~45%), NURTURE (~20%) separate cleanly
    score = 40
    if country in {"DE", "AT", "CH"}:
        score += 10
    elif country in {"NL", "FR", "GB"}:
        score += 7

    if 50 <= employees <= 450:
        score += 18
    elif 451 <= employees <= 1200:
        score += 4
    elif employees > 1200:
        score -= 22

    if not has_trust_center:
        score += 14
    else:
        score -= 10

    if "AUTOMOTIVE_TISAX_FIT" in signal_types:
        score += 12
    if "ENTERPRISE_SOC2_DEMAND" in signal_types:
        score += 7
    if "REGULATED_DATA_EXPOSURE" in signal_types:
        score += 5
    if "EXISTING_COMPLIANCE_MENTION" in signal_types and has_trust_center:
        score -= 8

    score = max(0, min(100, score))
    urgency: Literal["HOT", "WARM", "NURTURE"] = (
        "HOT" if score >= 80 else ("WARM" if score >= 55 else "NURTURE")
    )

    frameworks = ["ISO 27001", "GDPR"]
    if "AUTOMOTIVE_TISAX_FIT" in signal_types:
        frameworks.append("TISAX")
    if "ENTERPRISE_SOC2_DEMAND" in signal_types or country == "GB":
        frameworks.append("SOC 2")

    contacts = account_payload.get("contacts", [])
    committee = [
        f"{c.get('job_title') or 'Leader'} ({c.get('committee_role') or 'Evaluator'})"
        for c in contacts
    ] or ["Head of Security (Security Lead)", "CTO (Economic Buyer)"]

    evidence_snippets = [s["evidence"] for s in account_payload.get("signals", [])[:2]]
    why_now = (
        f"{company} ({employees} employees, {country}) ranked {urgency}: "
        + ("; ".join(evidence_snippets) if evidence_snippets else "European B2B expansion footprint.")
    )

    gap_note = (
        "without a public security trust center yet"
        if not has_trust_center
        else "with an existing security portal as you scale across enterprise audits"
    )
    opener = (
        f"Hi team at {company} — noticed you're scaling in {country} ({account_payload.get('industry', 'B2B')}) "
        f"{gap_note}. European teams around {employees} people automate "
        f"{' / '.join(frameworks[:2])} in weeks instead of months to unblock enterprise deals—worth a quick look?"
    )

    brief = AccountBrief(
        icp_fit_score=score,
        urgency_tier=urgency,
        recommended_frameworks=frameworks,
        target_buying_committee=committee,
        why_now_summary=why_now,
        bdr_opener=opener,
    )
    return brief, "dry-run-heuristic", 0.0


def enrich_account_with_claude(
    account_payload: dict[str, Any],
    *,
    api_key: str = "",
    dry_run: bool = False,
    client: anthropic.Anthropic | None = None,
) -> tuple[AccountBrief, str, float]:
    """Score an account and generate a grounded BDR brief via Claude API structured outputs."""
    if dry_run:
        return generate_mock_brief(account_payload)

    if client is None and not api_key:
        raise ValueError("ANTHROPIC_API_KEY is required when running outside --dry-run mode")

    model = select_model(account_payload)
    owns_client = client is None
    active_client = client or anthropic.Anthropic(api_key=api_key, max_retries=3)

    try:
        response = active_client.messages.create(
            model=model,
            max_tokens=700,
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Analyze this European B2B account, buying-committee contacts, and signals:\n"
                        f"{json.dumps(account_payload, indent=2)}"
                    ),
                }
            ],
            output_config={
                "format": {
                    "type": "json_schema",
                    "schema": BRIEF_JSON_SCHEMA,
                }
            },
        )
    finally:
        if owns_client:
            active_client.close()

    raw_text = response.content[0].text
    brief = AccountBrief.model_validate_json(raw_text)
    usage = response.usage
    cost_usd = estimate_cost_usd(model, usage.input_tokens, usage.output_tokens)
    return brief, model, cost_usd
