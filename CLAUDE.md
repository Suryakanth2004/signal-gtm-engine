# CLAUDE.md — Engineering Rules for signal-gtm-engine

This repository implements a production-minded Go-To-Market (GTM) engineering pipeline in Python + SQL + Claude API.

## Architecture Principles
- **Single Source of Truth:** Every account is keyed by its canonical root domain produced by `src/gtm_engine/normalizer.py:normalize_domain`. Never insert raw URLs or un-normalized domains directly into `accounts`.
- **Idempotency Everywhere:** Batch CSV re-runs (`ON CONFLICT(domain) DO UPDATE`), signal inserts (`UNIQUE(account_id, signal_type, evidence)`), and inbound webhooks (`webhook_events.idempotency_key`) must be safe to replay without creating duplicate records or duplicate rep alerts.
- **Fault Isolation (DLQ):** A failure scraping one website or calling Claude for one account must quarantine that entity in `dead_letter_queue` and continue processing the batch.

## Development Commands
- Run all unit tests: `pytest -v`
- Run pipeline in offline dry-run mode: `python -m gtm_engine.pipeline --input data/real_eu_accounts.csv --dry-run`
- Lint code: `ruff check src tests`

## Guardrails for AI Coding Assistants
1. Never hardcode API keys or webhook secrets; read from `src/gtm_engine/config.py`.
2. Any change to `sql/schema.sql` must be accompanied by updates to `src/gtm_engine/db.py` and `tests/test_db_dedupe.py`.
3. Keep external HTTP and LLM calls mockable so CI runs with zero network or API cost.
