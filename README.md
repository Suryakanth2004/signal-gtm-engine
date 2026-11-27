# signal-gtm-engine

An end-to-end **Go-To-Market (GTM) Intelligence Pipeline** built with **Python, SQL, FastAPI, HubSpot CRM v3, and the Claude API**.

It replaces fragmented BDR/AE spreadsheets with one reliable, idempotent system that:
1. **Ingests & deduplicates** messy CRM/CSV exports and live inbound webhooks into a normalized relational database (`accounts`, `contacts`, `intent_signals`, `ai_briefs`).
2. **Collects real public buying signals** from European company websites—respecting `robots.txt` and `Retry-After` headers—to detect `/security` or `trust.<domain>` gaps, automotive/TISAX triggers, enterprise SOC 2 expansion, and regulated data workflows.
3. **Enriches & scores accounts with Claude** (`claude-haiku-5-5` for routine triage, `claude-sonnet-5-5` for high-priority DACH accounts) using strict **Structured Outputs** (`output_config`) and calibrated `HOT` / `WARM` / `NURTURE` scoring tiers.
4. **Writes back to the CRM & routes rep alerts** via a `CRMAdapter` (`HubSpotCRMAdapter` for HubSpot CRM v3 Companies or `DryRunCRMAdapter` offline), pushes `HOT` Slack/Discord cards, serves a FastAPI GTM Command Center UI, and isolates transient failures into a `dead_letter_queue` for safe replay.

---

## System Architecture

```mermaid
flowchart LR
    CSV["Messy CRM CSV<br/>(25 rows, duplicates)"] --> Norm["Normalizer & Dedupe<br/>(canonical root domain)"]
    WH["FastAPI Webhook<br/>/webhooks/inbound-lead<br/>(HMAC + Atomic Idempotency)"] --> Norm
    Norm --> DB[("SQLite / PostgreSQL<br/>accounts + contacts<br/>buying committee")]
    DB --> Sig["HTTP Signal Collector<br/>(robots.txt + Retry-After + backoff)"]
    Sig -->|Success| Claude["Claude API Enricher<br/>(Structured JSON Output<br/>Haiku / Sonnet tiering)"]
    Sig -->|429 / Timeout| DLQ[("Dead-Letter Queue<br/>--replay-dlq")]
    Claude --> CRM["CRM Write-Back Adapter<br/>(HubSpot CRM v3 / Dry-Run)"]
    Claude -->|HOT Tier| Alert["Territory Router<br/>Slack / Discord / Markdown"]
    Claude --> DB
```

---

## Project Layout

```text
signal-gtm-engine/
├── .github/workflows/
│   ├── ci.yml                   # Ruff lint + pytest + offline dry-run smoke test
│   └── daily_sync.yml           # Weekday 06:00 UTC sync with actions/cache SQLite state
├── CLAUDE.md                    # Engineering conventions & Claude Code guardrails
├── pyproject.toml               # Package dependencies & tool config
├── sql/
│   ├── schema.sql               # Normalized CRM, signals, briefs, idempotency & DLQ tables
│   └── dedupe_queries.sql       # Window-function (ROW_NUMBER) audit & coverage queries
├── data/
│   └── real_eu_accounts.csv     # 20 real EU/UK company domains + 5 dirty duplicates (illustrative role contacts)
├── src/gtm_engine/
│   ├── config.py                # Env/Settings loader
│   ├── normalizer.py            # URL canonicalization, buying-committee & territory mapping
│   ├── db.py                    # Idempotent UPSERTs, atomic webhook keys, DLQ helpers
│   ├── signals.py               # robots.txt + Retry-After aware HTTP signal probe
│   ├── ai_enricher.py           # Claude API 2.x structured outputs + calibrated --dry-run mode
│   ├── crm_sync.py              # CRMAdapter protocol + HubSpot CRM v3 write-back
│   ├── router.py                # Territory alerts (Slack/Discord/Markdown + JSON telemetry)
│   ├── dashboard.py             # FastAPI GTM Command Center UI data & HTML renderer
│   ├── webhook_api.py           # FastAPI inbound lead receiver + Command Center endpoints
│   └── pipeline.py              # CLI orchestrator (--dry-run, --skip-http, --replay-dlq)
└── tests/                       # 26 unit & integration tests (zero API cost in CI)
```

---

## Quickstart

### 1. Setup & Install
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
cp .env.example .env
```

### 2. Run Tests & Linter
```bash
ruff check src tests
pytest -v
```

### 3. Run the Pipeline
- **Offline dry-run with live HTTP signal probing (no Anthropic key needed):**
  ```bash
  python -m gtm_engine.pipeline --input data/real_eu_accounts.csv --dry-run
  ```
- **Live Claude API + optional HubSpot CRM write-back (set `ANTHROPIC_API_KEY` and optional `HUBSPOT_ACCESS_TOKEN` in `.env`):**
  ```bash
  python -m gtm_engine.pipeline --input data/real_eu_accounts.csv --replay-dlq
  ```
- **Start the GTM Command Center UI & Inbound Webhook Server:**
  ```bash
  uvicorn gtm_engine.webhook_api:app --reload
  ```
  - Open **http://127.0.0.1:8000/** for the interactive **GTM Command Center** (KPIs, region/urgency filters, buying-committee inspector, copyable BDR openers, and one-click DLQ replay).
  - Open **http://127.0.0.1:8000/docs** for the interactive FastAPI Swagger docs.

---

## Data Ethics, Scraping & GDPR Notes

- **Illustrative Contact Placeholders:** `data/real_eu_accounts.csv` uses **20 real European B2B company domains** paired with **illustrative role-based contact placeholders** (e.g., `security-lead@tacto.ai`) so the repository models buying committees (`Security Lead`, `Economic Buyer`, `Champion`) without scraping or committing anyone's personal PII.
- **`robots.txt` & Rate-Limit Etiquette:** `signals.py` identifies itself with an explicit `User-Agent` (`SignalGTMEngine/0.1`), checks `/robots.txt` before probing a domain, and honors `Retry-After` headers on `429` responses (capped safely with exponential jitter).
- **Production GDPR Posture:** In production, inbound webhook payloads (`webhook_events`) would hold minimal retention windows (e.g., 30-day TTL purge), EU-region hosting for PostgreSQL, and lawful-interest / consent flags before enrolling personal B2B emails into outbound sequences.

---

## Reliability & Engineering Details

- **Atomic Webhook Idempotency:** `register_webhook_event()` executes a single `INSERT OR IGNORE INTO webhook_events (idempotency_key, ...)` statement with `idempotency_key` as `PRIMARY KEY`, avoiding read-then-write race conditions.
- **Constant-Time HMAC Verification:** `verify_hmac_signature()` uses `hmac.compare_digest()` on raw request bytes to prevent timing side-channel attacks.
- **Scheduled Cron Persistence:** `.github/workflows/daily_sync.yml` uses `actions/cache@v4` to persist `data/gtm_engine.db` across GitHub Actions scheduled runs as a zero-infra demo; in production this swaps cleanly to managed PostgreSQL.

---

## Scaling to 10x Volume & Known Trade-Offs

| Dimension | Current Implementation | 10x Production Path |
| :--- | :--- | :--- |
| **Database** | SQLite (`WAL`/FKs) for zero-setup portability | Swap connection layer to **PostgreSQL** (`psycopg` + `INSERT ... ON CONFLICT DO NOTHING`) |
| **HTTP Probing** | Sequential `httpx.Client` (~79s for 20 sites) | `asyncio` + `httpx.AsyncClient` bounded by `asyncio.Semaphore` + per-domain rate limiters |
| **LLM Cost** | Haiku/Sonnet tiering + `output_config` JSON schema | Use **Anthropic Message Batches API** for overnight runs (50% cost reduction) |
| **Webhooks** | Synchronous FastAPI handler | Enqueue validated payloads onto Redis/SQS worker queue and return `202 Accepted` |
| **CRM Sync** | `HubSpotCRMAdapter` (Companies search + upsert) | Add HubSpot batch endpoints + contact-to-company associations + bidirectional webhook sync |
