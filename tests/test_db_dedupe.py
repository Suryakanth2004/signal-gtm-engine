"""Integration tests for SQLite schema, UPSERT deduplication, and CSV loading."""

import csv
from pathlib import Path

from gtm_engine.db import enqueue_dlq, get_connection, init_db, record_signal, upsert_account, upsert_contact

REAL_CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "real_eu_accounts.csv"


def test_csv_dedupe_merges_messy_duplicates(tmp_path: Path) -> None:
    db_path = tmp_path / "test_gtm.db"
    init_db(db_path)

    rows_read = 0
    duplicates_merged = 0

    with REAL_CSV_PATH.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        with get_connection(db_path) as conn:
            for row in reader:
                rows_read += 1
                account_id, was_merged = upsert_account(
                    conn,
                    company_name=row["company_name"],
                    raw_domain=row["domain"],
                    country_code=row["country_code"],
                    industry=row["industry"],
                    employee_count=int(row["employee_count"]),
                )
                if was_merged:
                    duplicates_merged += 1

                upsert_contact(
                    conn,
                    account_id=account_id,
                    raw_email=row["contact_email"],
                    full_name=row["contact_name"],
                    job_title=row["job_title"],
                )

    assert rows_read == 25
    assert duplicates_merged == 5

    with get_connection(db_path) as conn:
        account_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        contact_count = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
        tacto = conn.execute(
            "SELECT employee_count, assigned_region FROM accounts WHERE domain = 'tacto.ai'"
        ).fetchone()
        tacto_contacts = conn.execute(
            """
            SELECT c.email, c.committee_role
            FROM contacts c
            JOIN accounts a ON a.id = c.account_id
            WHERE a.domain = 'tacto.ai'
            ORDER BY c.email
            """
        ).fetchall()

    # 20 unique companies and 24 unique emails (vp-sales@parloa.com appears twice and merges cleanly)
    assert account_count == 20
    assert contact_count == 24
    assert tacto["employee_count"] == 125  # MAX(120, 125) kept on merge
    assert tacto["assigned_region"] == "DACH"
    assert [(r["email"], r["committee_role"]) for r in tacto_contacts] == [
        ("cto@tacto.ai", "Economic Buyer"),
        ("security-lead@tacto.ai", "Security Lead"),
    ]


def test_signal_idempotency_and_dlq(tmp_path: Path) -> None:
    db_path = tmp_path / "test_signals.db"
    init_db(db_path)

    with get_connection(db_path) as conn:
        account_id, _ = upsert_account(conn, company_name="Tacto", raw_domain="tacto.ai", country_code="DE")
        first = record_signal(
            conn,
            account_id=account_id,
            signal_type="MISSING_TRUST_CENTER",
            signal_source="http_probe",
            evidence="GET /security returned 404",
        )
        second = record_signal(
            conn,
            account_id=account_id,
            signal_type="MISSING_TRUST_CENTER",
            signal_source="http_probe",
            evidence="GET /security returned 404",
        )
        enqueue_dlq(
            conn,
            stage="SIGNAL_FETCH",
            entity_key="broken-site.example",
            error_type="TimeoutException",
            error_message="Timed out after 8s",
            payload={"domain": "broken-site.example"},
        )
        dlq_count = conn.execute("SELECT COUNT(*) FROM dead_letter_queue").fetchone()[0]

    assert first is True
    assert second is False
    assert dlq_count == 1
