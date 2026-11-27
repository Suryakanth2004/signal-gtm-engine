"""Integration tests for FastAPI inbound webhook verification and idempotency."""

import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from gtm_engine.config import Settings
from gtm_engine.webhook_api import create_app


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_webhook_rejects_bad_signature_and_dedupes_idempotency_key(tmp_path: Path) -> None:
    settings = Settings(
        anthropic_api_key="",
        db_path=tmp_path / "webhook.db",
        webhook_secret="super-secret-test",
        alert_webhook_url="",
        dry_run=True,
        output_dir=tmp_path / "output",
    )
    app = create_app(settings, skip_http=True)
    client = TestClient(app)

    payload = {
        "event_id": "evt-001",
        "source": "website_demo_form",
        "company_name": "Tacto",
        "domain": "https://www.tacto.ai/?utm_source=ads",
        "country_code": "DE",
        "industry": "Industrial Procurement SaaS",
        "employee_count": 125,
        "contact_email": "security-lead@tacto.ai",
        "contact_name": "Lukas Weber",
        "job_title": "Head of Security",
    }
    raw_body = json.dumps(payload).encode("utf-8")

    # 1. Bad signature -> 401
    bad_resp = client.post(
        "/webhooks/inbound-lead",
        content=raw_body,
        headers={"X-Webhook-Signature": "sha256=wrong", "Content-Type": "application/json"},
    )
    assert bad_resp.status_code == 401

    # 2. Valid signature -> processed
    sig = _sign(raw_body, settings.webhook_secret)
    ok_resp = client.post(
        "/webhooks/inbound-lead",
        content=raw_body,
        headers={
            "X-Webhook-Signature": sig,
            "X-Idempotency-Key": "idem-tacto-001",
            "Content-Type": "application/json",
        },
    )
    assert ok_resp.status_code == 201
    data = ok_resp.json()
    assert data["status"] == "processed"
    assert data["domain"] == "tacto.ai"
    assert data["assigned_rep"] == "DACH_AE_Team"

    # 3. Replay same idempotency key -> safely ignored
    dup_resp = client.post(
        "/webhooks/inbound-lead",
        content=raw_body,
        headers={
            "X-Webhook-Signature": sig,
            "X-Idempotency-Key": "idem-tacto-001",
            "Content-Type": "application/json",
        },
    )
    assert dup_resp.status_code == 201
    assert dup_resp.json()["status"] == "duplicate_ignored"

    # 4. Dashboard UI & JSON API reflect ingested account
    ui_resp = client.get("/")
    assert ui_resp.status_code == 200
    assert "Signal GTM Engine" in ui_resp.text

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash = dash_resp.json()
    assert dash["kpis"]["total_accounts"] == 1
    assert dash["accounts"][0]["domain"] == "tacto.ai"
