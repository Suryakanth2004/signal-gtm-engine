"""FastAPI inbound lead webhook receiver with HMAC verification and idempotency."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from gtm_engine.ai_enricher import enrich_account_with_claude
from gtm_engine.config import Settings
from gtm_engine.dashboard import get_dashboard_data, render_dashboard_html
from gtm_engine.db import (
    get_connection,
    init_db,
    record_signal,
    register_webhook_event,
    save_ai_brief,
    upsert_account,
    upsert_contact,
)
from gtm_engine.pipeline import run_pipeline
from gtm_engine.signals import collect_domain_signals


class InboundLeadPayload(BaseModel):
    """Schema for incoming marketing/form/CRM lead webhooks."""

    event_id: str = Field(min_length=3)
    source: str = Field(default="inbound_form")
    company_name: str = Field(min_length=1)
    domain: str = Field(min_length=3)
    country_code: str | None = None
    industry: str | None = None
    employee_count: int | None = None
    contact_email: str | None = None
    contact_name: str | None = None
    job_title: str | None = None


def verify_hmac_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    """Validate `X-Webhook-Signature` against HMAC-SHA256 of the raw request body."""
    if not signature_header:
        return False
    expected_digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature_header.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected_digest, provided)


def create_app(settings: Settings | None = None, *, skip_http: bool = False) -> FastAPI:
    """Create a configured FastAPI app (injectable settings make testing clean)."""
    active_settings = settings or Settings.from_env()
    init_db(active_settings.db_path)

    app = FastAPI(title="Signal GTM Engine Webhook API", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    def dashboard_home() -> str:
        return render_dashboard_html()

    @app.get("/api/dashboard")
    def dashboard_data() -> dict:
        with get_connection(active_settings.db_path) as conn:
            return get_dashboard_data(conn)

    @app.post("/api/replay-dlq")
    def replay_dlq_endpoint() -> dict:
        effective_settings = Settings(
            anthropic_api_key=active_settings.anthropic_api_key,
            db_path=active_settings.db_path,
            webhook_secret=active_settings.webhook_secret,
            alert_webhook_url=active_settings.alert_webhook_url,
            dry_run=active_settings.dry_run or not active_settings.anthropic_api_key,
            output_dir=active_settings.output_dir,
        )
        return run_pipeline(
            Path("__replay_only__"),
            settings=effective_settings,
            skip_http=skip_http,
            replay_dlq=True,
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhooks/inbound-lead", status_code=status.HTTP_201_CREATED)
    async def inbound_lead(
        request: Request,
        x_webhook_signature: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> dict:
        raw_body = await request.body()
        if not verify_hmac_signature(raw_body, x_webhook_signature, active_settings.webhook_secret):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-Webhook-Signature",
            )

        payload_dict = json.loads(raw_body.decode("utf-8"))
        lead = InboundLeadPayload.model_validate(payload_dict)
        idem_key = x_idempotency_key or lead.event_id

        with get_connection(active_settings.db_path) as conn:
            is_new = register_webhook_event(
                conn,
                idempotency_key=idem_key,
                source=lead.source,
                payload=payload_dict,
            )
            if not is_new:
                return {"status": "duplicate_ignored", "idempotency_key": idem_key}

            account_id, was_merged = upsert_account(
                conn,
                company_name=lead.company_name,
                raw_domain=lead.domain,
                country_code=lead.country_code,
                industry=lead.industry,
                employee_count=lead.employee_count,
            )
            if lead.contact_email:
                upsert_contact(
                    conn,
                    account_id=account_id,
                    raw_email=lead.contact_email,
                    full_name=lead.contact_name,
                    job_title=lead.job_title,
                )

            row = dict(conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone())
            bundle = collect_domain_signals(
                row["domain"],
                skip_http=skip_http,
                industry_hint=row.get("industry"),
                employee_count=row.get("employee_count"),
            )
            for sig in bundle.signals:
                record_signal(
                    conn,
                    account_id=account_id,
                    signal_type=sig.signal_type,
                    signal_source=sig.signal_source,
                    evidence=sig.evidence,
                )

            brief, model_used, cost_usd = enrich_account_with_claude(
                {
                    "company_name": row["company_name"],
                    "domain": row["domain"],
                    "country_code": row.get("country_code"),
                    "industry": row.get("industry"),
                    "employee_count": row.get("employee_count"),
                    "assigned_region": row.get("assigned_region"),
                    "has_trust_center": bundle.has_trust_center,
                    "signals": [
                        {
                            "signal_type": s.signal_type,
                            "signal_source": s.signal_source,
                            "evidence": s.evidence,
                        }
                        for s in bundle.signals
                    ],
                },
                api_key=active_settings.anthropic_api_key,
                dry_run=active_settings.dry_run or not active_settings.anthropic_api_key,
            )
            save_ai_brief(
                conn,
                account_id=account_id,
                model_used=model_used,
                icp_score=brief.icp_fit_score,
                has_trust_center=bundle.has_trust_center,
                urgency_tier=brief.urgency_tier,
                recommended_frameworks=brief.recommended_frameworks,
                why_now_summary=brief.why_now_summary,
                bdr_opener=brief.bdr_opener,
                token_cost_usd=cost_usd,
            )

        return {
            "status": "processed",
            "idempotency_key": idem_key,
            "domain": row["domain"],
            "was_duplicate_account_merged": was_merged,
            "icp_fit_score": brief.icp_fit_score,
            "urgency_tier": brief.urgency_tier,
            "assigned_rep": row["assigned_rep"],
        }

    return app


app = create_app()
