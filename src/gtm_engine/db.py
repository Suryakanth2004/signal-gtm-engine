"""SQLite persistence layer with idempotent UPSERTs and Dead-Letter Queue (DLQ)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from gtm_engine.normalizer import (
    assign_territory,
    classify_buying_committee,
    normalize_domain,
    normalize_email,
)

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "sql" / "schema.sql"


@contextmanager
def get_connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with foreign keys enforced and dict-like rows."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path) -> None:
    """Create tables and indexes idempotently from sql/schema.sql."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)


def upsert_account(
    conn: sqlite3.Connection,
    *,
    company_name: str,
    raw_domain: str,
    country_code: str | None = None,
    industry: str | None = None,
    employee_count: int | None = None,
) -> tuple[int, bool]:
    """Insert or merge an account keyed by canonical domain.

    Returns (account_id, was_duplicate_merged).
    """
    domain = normalize_domain(raw_domain)
    region, rep = assign_territory(country_code)

    existing = conn.execute(
        "SELECT id FROM accounts WHERE domain = ?",
        (domain,),
    ).fetchone()
    was_merged = existing is not None

    conn.execute(
        """
        INSERT INTO accounts (
            domain, company_name, country_code, industry,
            employee_count, assigned_region, assigned_rep
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(domain) DO UPDATE SET
            company_name = COALESCE(excluded.company_name, accounts.company_name),
            country_code = COALESCE(excluded.country_code, accounts.country_code),
            industry = COALESCE(excluded.industry, accounts.industry),
            employee_count = MAX(COALESCE(accounts.employee_count, 0), COALESCE(excluded.employee_count, 0)),
            assigned_region = COALESCE(excluded.assigned_region, accounts.assigned_region),
            assigned_rep = COALESCE(excluded.assigned_rep, accounts.assigned_rep),
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            domain,
            company_name.strip(),
            (country_code or "").strip().upper() or None,
            industry.strip() if industry else None,
            employee_count,
            region,
            rep,
        ),
    )

    row = conn.execute("SELECT id FROM accounts WHERE domain = ?", (domain,)).fetchone()
    assert row is not None
    return int(row["id"]), was_merged


def upsert_contact(
    conn: sqlite3.Connection,
    *,
    account_id: int,
    raw_email: str,
    full_name: str | None = None,
    job_title: str | None = None,
) -> int:
    """Insert or update a contact linked to an account with buying-committee role."""
    email = normalize_email(raw_email)
    committee_role = classify_buying_committee(job_title)

    conn.execute(
        """
        INSERT INTO contacts (account_id, email, full_name, job_title, committee_role)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(email) DO UPDATE SET
            account_id = excluded.account_id,
            full_name = COALESCE(excluded.full_name, contacts.full_name),
            job_title = COALESCE(excluded.job_title, contacts.job_title),
            committee_role = excluded.committee_role,
            updated_at = CURRENT_TIMESTAMP
        """,
        (account_id, email, full_name, job_title, committee_role),
    )

    row = conn.execute("SELECT id FROM contacts WHERE email = ?", (email,)).fetchone()
    assert row is not None
    return int(row["id"])


def record_signal(
    conn: sqlite3.Connection,
    *,
    account_id: int,
    signal_type: str,
    signal_source: str,
    evidence: str,
) -> bool:
    """Insert an intent signal idempotently; returns True if newly inserted."""
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO intent_signals (account_id, signal_type, signal_source, evidence)
        VALUES (?, ?, ?, ?)
        """,
        (account_id, signal_type, signal_source, evidence),
    )
    return cursor.rowcount > 0


def enqueue_dlq(
    conn: sqlite3.Connection,
    *,
    stage: str,
    entity_key: str,
    error_type: str,
    error_message: str,
    payload: dict | None = None,
) -> None:
    """Quarantine a failed record so the batch pipeline never crashes."""
    conn.execute(
        """
        INSERT INTO dead_letter_queue (stage, entity_key, error_type, error_message, payload_json)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            stage,
            entity_key,
            error_type,
            error_message[:500],
            json.dumps(payload) if payload is not None else None,
        ),
    )


def save_ai_brief(
    conn: sqlite3.Connection,
    *,
    account_id: int,
    model_used: str,
    icp_score: int,
    has_trust_center: bool,
    urgency_tier: str,
    recommended_frameworks: list[str],
    why_now_summary: str,
    bdr_opener: str,
    token_cost_usd: float,
) -> None:
    """Persist an AI brief and sync score/trust-center state back to accounts."""
    conn.execute(
        """
        INSERT INTO ai_briefs (
            account_id, model_used, urgency_tier, recommended_frameworks,
            why_now_summary, bdr_opener, token_cost_usd
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(account_id) DO UPDATE SET
            model_used = excluded.model_used,
            urgency_tier = excluded.urgency_tier,
            recommended_frameworks = excluded.recommended_frameworks,
            why_now_summary = excluded.why_now_summary,
            bdr_opener = excluded.bdr_opener,
            token_cost_usd = excluded.token_cost_usd,
            generated_at = CURRENT_TIMESTAMP
        """,
        (
            account_id,
            model_used,
            urgency_tier,
            json.dumps(recommended_frameworks),
            why_now_summary,
            bdr_opener,
            token_cost_usd,
        ),
    )
    conn.execute(
        """
        UPDATE accounts
        SET icp_score = ?,
            has_trust_center = ?,
            last_enriched_at = CURRENT_TIMESTAMP,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (icp_score, int(has_trust_center), account_id),
    )


def register_webhook_event(
    conn: sqlite3.Connection,
    *,
    idempotency_key: str,
    source: str,
    payload: dict,
) -> bool:
    """Record a webhook event idempotently; returns False if already processed."""
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO webhook_events (idempotency_key, source, payload_json)
        VALUES (?, ?, ?)
        """,
        (idempotency_key, source, json.dumps(payload)),
    )
    return cursor.rowcount > 0


def get_unresolved_dlq(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Fetch unresolved Dead-Letter Queue entries ordered oldest-first."""
    return conn.execute(
        "SELECT * FROM dead_letter_queue WHERE resolved = 0 ORDER BY id ASC"
    ).fetchall()


def mark_dlq_resolved(conn: sqlite3.Connection, dlq_id: int) -> None:
    """Mark a Dead-Letter Queue entry as resolved after successful replay."""
    conn.execute(
        "UPDATE dead_letter_queue SET resolved = 1, retry_count = retry_count + 1 WHERE id = ?",
        (dlq_id,),
    )


def increment_dlq_retry(conn: sqlite3.Connection, dlq_id: int, error_message: str) -> None:
    """Increment retry counter and update error message when replay fails."""
    conn.execute(
        "UPDATE dead_letter_queue SET retry_count = retry_count + 1, error_message = ? WHERE id = ?",
        (error_message[:500], dlq_id),
    )


def fetch_actionable_accounts(conn: sqlite3.Connection, min_score: int = 0) -> list[dict]:
    """Load accounts joined with briefs, signals, and contacts for alerting."""
    rows = conn.execute(
        """
        SELECT
            a.id,
            a.domain,
            a.company_name,
            a.country_code,
            a.industry,
            a.employee_count,
            a.has_trust_center,
            a.icp_score,
            a.assigned_region,
            a.assigned_rep,
            b.urgency_tier,
            b.recommended_frameworks,
            b.why_now_summary,
            b.bdr_opener,
            b.model_used
        FROM accounts a
        JOIN ai_briefs b ON b.account_id = a.id
        WHERE a.icp_score >= ?
        ORDER BY a.icp_score DESC, a.domain ASC
        """,
        (min_score,),
    ).fetchall()

    results: list[dict] = []
    for row in rows:
        item = dict(row)
        item["recommended_frameworks"] = json.loads(item["recommended_frameworks"])
        item["signals"] = [
            dict(s)
            for s in conn.execute(
                "SELECT signal_type, signal_source, evidence FROM intent_signals WHERE account_id = ?",
                (row["id"],),
            ).fetchall()
        ]
        item["contacts"] = [
            dict(c)
            for c in conn.execute(
                "SELECT email, full_name, job_title, committee_role FROM contacts WHERE account_id = ?",
                (row["id"],),
            ).fetchall()
        ]
        results.append(item)
    return results
