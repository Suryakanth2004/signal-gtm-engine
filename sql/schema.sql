-- Relational CRM & GTM Intelligence Schema (SQLite / PostgreSQL compatible concepts)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL UNIQUE,              -- Canonical root domain, e.g. "tacto.ai"
    company_name TEXT NOT NULL,
    country_code TEXT,                        -- ISO 3166-1 alpha-2: "DE", "CH", "FR", "NL", "GB"
    industry TEXT,
    employee_count INTEGER,
    has_trust_center BOOLEAN NOT NULL DEFAULT 0,
    icp_score INTEGER NOT NULL DEFAULT 0,
    assigned_region TEXT,                     -- "DACH" | "EU" | "UK" | "ROW"
    assigned_rep TEXT,
    last_enriched_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_accounts_region_score
    ON accounts(assigned_region, icp_score DESC);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    email TEXT NOT NULL UNIQUE,
    full_name TEXT,
    job_title TEXT,
    committee_role TEXT,                      -- "Economic Buyer" | "Security Lead" | "Champion" | "Evaluator"
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_contacts_account_id
    ON contacts(account_id);

CREATE TABLE IF NOT EXISTS intent_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    signal_type TEXT NOT NULL,                -- e.g. "MISSING_TRUST_CENTER", "AUTOMOTIVE_TISAX_FIT"
    signal_source TEXT NOT NULL,              -- e.g. "http_probe", "homepage_scan", "csv_import"
    evidence TEXT NOT NULL,
    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(account_id, signal_type, evidence)
);

CREATE TABLE IF NOT EXISTS ai_briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    model_used TEXT NOT NULL,
    urgency_tier TEXT NOT NULL,               -- "HOT" | "WARM" | "NURTURE"
    recommended_frameworks TEXT NOT NULL,     -- JSON array of frameworks (ISO 27001, SOC 2, TISAX, GDPR)
    why_now_summary TEXT NOT NULL,
    bdr_opener TEXT NOT NULL,
    token_cost_usd REAL NOT NULL DEFAULT 0.0,
    generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS webhook_events (
    idempotency_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dead_letter_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stage TEXT NOT NULL,                      -- "INGEST" | "SIGNAL_FETCH" | "CLAUDE_ENRICH" | "ALERT_PUSH"
    entity_key TEXT NOT NULL,
    error_type TEXT NOT NULL,
    error_message TEXT NOT NULL,
    payload_json TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    resolved INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
