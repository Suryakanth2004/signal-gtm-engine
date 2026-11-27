"""End-to-end CLI pipeline: ingest, dedupe, signal probe, Claude enrich, route, and DLQ replay."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anthropic
import httpx
from pydantic import ValidationError

from gtm_engine.ai_enricher import enrich_account_with_claude
from gtm_engine.config import PROJECT_ROOT, Settings
from gtm_engine.crm_sync import DryRunCRMAdapter, HubSpotCRMAdapter
from gtm_engine.db import (
    enqueue_dlq,
    fetch_actionable_accounts,
    get_connection,
    get_unresolved_dlq,
    increment_dlq_retry,
    init_db,
    mark_dlq_resolved,
    record_signal,
    save_ai_brief,
    upsert_account,
    upsert_contact,
)
from gtm_engine.router import dispatch_alerts
from gtm_engine.signals import RateLimitError, collect_domain_signals

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("gtm_engine.pipeline")


@dataclass
class RunMetrics:
    accounts_ingested: int = 0
    duplicates_merged: int = 0
    signals_detected: int = 0
    accounts_enriched: int = 0
    crm_records_synced: int = 0
    hot_alerts_sent: int = 0
    dlq_failures: int = 0
    total_llm_cost_usd: float = 0.0
    duration_sec: float = 0.0
    tier_distribution: dict[str, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "accounts_ingested": self.accounts_ingested,
            "duplicates_merged": self.duplicates_merged,
            "signals_detected": self.signals_detected,
            "accounts_enriched": self.accounts_enriched,
            "crm_records_synced": self.crm_records_synced,
            "hot_alerts_sent": self.hot_alerts_sent,
            "dlq_failures": self.dlq_failures,
            "tier_distribution": self.tier_distribution or {"HOT": 0, "WARM": 0, "NURTURE": 0},
            "total_llm_cost_usd": round(self.total_llm_cost_usd, 6),
            "duration_sec": round(self.duration_sec, 2),
        }


def _enrich_single_account(
    conn: Any,
    account_row: dict[str, Any],
    *,
    settings: Settings,
    http_client: httpx.Client | None,
    skip_http: bool,
    metrics: RunMetrics,
) -> None:
    """Run signal collection + AI enrichment for one account, isolating failures to DLQ."""
    account_id = int(account_row["id"])
    domain = str(account_row["domain"])

    try:
        bundle = collect_domain_signals(
            domain,
            client=http_client,
            skip_http=skip_http,
            industry_hint=account_row.get("industry"),
            employee_count=account_row.get("employee_count"),
        )
    except (httpx.HTTPError, RateLimitError) as exc:
        metrics.dlq_failures += 1
        enqueue_dlq(
            conn,
            stage="SIGNAL_FETCH",
            entity_key=domain,
            error_type=type(exc).__name__,
            error_message=str(exc),
            payload={"account_id": account_id, "domain": domain},
        )
        logger.warning("Quarantined %s during SIGNAL_FETCH: %s", domain, exc)
        return

    for sig in bundle.signals:
        if record_signal(
            conn,
            account_id=account_id,
            signal_type=sig.signal_type,
            signal_source=sig.signal_source,
            evidence=sig.evidence,
        ):
            metrics.signals_detected += 1

    contacts = [
        dict(c)
        for c in conn.execute(
            "SELECT email, full_name, job_title, committee_role FROM contacts WHERE account_id = ?",
            (account_id,),
        ).fetchall()
    ]
    all_signals = [
        dict(s)
        for s in conn.execute(
            "SELECT signal_type, signal_source, evidence FROM intent_signals WHERE account_id = ?",
            (account_id,),
        ).fetchall()
    ]

    payload = {
        "company_name": account_row["company_name"],
        "domain": domain,
        "country_code": account_row.get("country_code"),
        "industry": account_row.get("industry"),
        "employee_count": account_row.get("employee_count"),
        "assigned_region": account_row.get("assigned_region"),
        "has_trust_center": bundle.has_trust_center,
        "homepage_excerpt": bundle.homepage_excerpt[:1000],
        "contacts": contacts,
        "signals": all_signals,
    }

    try:
        brief, model_used, cost_usd = enrich_account_with_claude(
            payload,
            api_key=settings.anthropic_api_key,
            dry_run=settings.dry_run,
        )
    except (anthropic.APIError, ValidationError, ValueError) as exc:
        metrics.dlq_failures += 1
        enqueue_dlq(
            conn,
            stage="CLAUDE_ENRICH",
            entity_key=domain,
            error_type=type(exc).__name__,
            error_message=str(exc),
            payload={"account_id": account_id, "domain": domain},
        )
        logger.warning("Quarantined %s during CLAUDE_ENRICH: %s", domain, exc)
        return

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
    metrics.accounts_enriched += 1
    metrics.total_llm_cost_usd += cost_usd


def run_pipeline(
    input_csv: Path,
    *,
    settings: Settings,
    skip_http: bool = False,
    replay_dlq: bool = False,
) -> dict[str, Any]:
    """Execute the full GTM pipeline and return structured JSON metrics."""
    started = time.perf_counter()
    init_db(settings.db_path)
    metrics = RunMetrics()

    touched_account_ids: set[int] = set()

    with get_connection(settings.db_path) as conn:
        if input_csv.exists():
            with input_csv.open("r", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    metrics.accounts_ingested += 1
                    try:
                        emp = int(row["employee_count"]) if row.get("employee_count") else None
                        account_id, was_merged = upsert_account(
                            conn,
                            company_name=row["company_name"],
                            raw_domain=row["domain"],
                            country_code=row.get("country_code"),
                            industry=row.get("industry"),
                            employee_count=emp,
                        )
                        if was_merged:
                            metrics.duplicates_merged += 1
                        touched_account_ids.add(account_id)

                        if row.get("contact_email"):
                            upsert_contact(
                                conn,
                                account_id=account_id,
                                raw_email=row["contact_email"],
                                full_name=row.get("contact_name"),
                                job_title=row.get("job_title"),
                            )
                    except (KeyError, TypeError, ValueError) as exc:
                        metrics.dlq_failures += 1
                        enqueue_dlq(
                            conn,
                            stage="INGEST",
                            entity_key=row.get("domain") or row.get("company_name") or "unknown",
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                            payload=dict(row),
                        )

        headers = {"User-Agent": "SignalGTMEngine/0.1 (+https://github.com/signal-gtm-engine)"}
        with httpx.Client(headers=headers) as http_client:
            if touched_account_ids:
                placeholders = ",".join("?" for _ in touched_account_ids)
                account_rows = conn.execute(
                    f"SELECT * FROM accounts WHERE id IN ({placeholders}) ORDER BY id ASC",
                    tuple(sorted(touched_account_ids)),
                ).fetchall()
                for row in account_rows:
                    _enrich_single_account(
                        conn,
                        dict(row),
                        settings=settings,
                        http_client=http_client,
                        skip_http=skip_http,
                        metrics=metrics,
                    )

            if replay_dlq:
                for entry in get_unresolved_dlq(conn):
                    payload_data = json.loads(entry["payload_json"] or "{}")
                    domain = payload_data.get("domain") or entry["entity_key"]
                    row = conn.execute("SELECT * FROM accounts WHERE domain = ?", (domain,)).fetchone()
                    if row is None:
                        increment_dlq_retry(conn, entry["id"], "Account missing during DLQ replay")
                        continue
                    before_failures = metrics.dlq_failures
                    _enrich_single_account(
                        conn,
                        dict(row),
                        settings=settings,
                        http_client=http_client,
                        skip_http=skip_http,
                        metrics=metrics,
                    )
                    if metrics.dlq_failures == before_failures:
                        mark_dlq_resolved(conn, entry["id"])
                    else:
                        increment_dlq_retry(conn, entry["id"], "Replay failed again")

        actionable = fetch_actionable_accounts(conn)
        metrics.tier_distribution = {
            "HOT": sum(1 for a in actionable if a.get("urgency_tier") == "HOT"),
            "WARM": sum(1 for a in actionable if a.get("urgency_tier") == "WARM"),
            "NURTURE": sum(1 for a in actionable if a.get("urgency_tier") == "NURTURE"),
        }

        use_live_hubspot = bool(settings.hubspot_access_token) and not settings.dry_run
        crm_adapter: HubSpotCRMAdapter | DryRunCRMAdapter = (
            HubSpotCRMAdapter(settings.hubspot_access_token)
            if use_live_hubspot
            else DryRunCRMAdapter(settings.output_dir)
        )
        for account in actionable:
            try:
                crm_adapter.sync_account(account)
                metrics.crm_records_synced += 1
            except (httpx.HTTPError, RateLimitError, ValueError) as exc:
                metrics.dlq_failures += 1
                enqueue_dlq(
                    conn,
                    stage="CRM_SYNC",
                    entity_key=account["domain"],
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    payload={"account_id": account["id"], "domain": account["domain"]},
                )
        if isinstance(crm_adapter, DryRunCRMAdapter):
            crm_adapter.flush()

    metrics.duration_sec = time.perf_counter() - started
    summary_dict = metrics.to_dict()
    hot_alerts_sent = dispatch_alerts(
        actionable,
        output_dir=settings.output_dir,
        run_summary=summary_dict,
        alert_webhook_url=settings.alert_webhook_url,
        dry_run=settings.dry_run,
    )
    metrics.hot_alerts_sent = hot_alerts_sent
    final_summary = metrics.to_dict()
    (settings.output_dir / "latest_run_summary.json").write_text(
        json.dumps(final_summary, indent=2),
        encoding="utf-8",
    )
    return final_summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Signal GTM Engine pipeline.")
    parser.add_argument(
        "--input",
        type=Path,
        default=PROJECT_ROOT / "data" / "real_eu_accounts.csv",
        help="Path to the accounts CSV file.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run ingestion, dedupe, signals, and deterministic mock scoring without Claude API calls.",
    )
    parser.add_argument(
        "--skip-http",
        action="store_true",
        help="Skip live website scraping (useful for fast offline CI checks).",
    )
    parser.add_argument(
        "--replay-dlq",
        action="store_true",
        help="Replay unresolved entries in the dead_letter_queue table.",
    )
    args = parser.parse_args()

    settings = Settings.from_env(dry_run_override=True if args.dry_run else None)
    summary = run_pipeline(
        args.input,
        settings=settings,
        skip_http=args.skip_http,
        replay_dlq=args.replay_dlq,
    )
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
