"""End-to-end integration test for the CLI pipeline in offline dry-run mode."""

from pathlib import Path

from gtm_engine.config import Settings
from gtm_engine.pipeline import run_pipeline

REAL_CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "real_eu_accounts.csv"


def test_end_to_end_pipeline_dry_run_skip_http(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    settings = Settings(
        anthropic_api_key="",
        db_path=tmp_path / "e2e.db",
        webhook_secret="test-secret",
        alert_webhook_url="",
        dry_run=True,
        output_dir=output_dir,
    )

    summary = run_pipeline(REAL_CSV_PATH, settings=settings, skip_http=True)

    assert summary["accounts_ingested"] == 25
    assert summary["duplicates_merged"] == 5
    assert summary["accounts_enriched"] == 20
    assert summary["crm_records_synced"] == 20
    assert summary["dlq_failures"] == 0
    assert (output_dir / "daily_rep_alerts.md").exists()
    assert (output_dir / "latest_run_summary.json").exists()
    assert (output_dir / "crm_sync_payloads.json").exists()
