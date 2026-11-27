"""Runtime configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    """Application settings resolved at startup."""

    anthropic_api_key: str
    db_path: Path
    webhook_secret: str
    alert_webhook_url: str
    dry_run: bool
    output_dir: Path
    hubspot_access_token: str = ""

    @classmethod
    def from_env(cls, dry_run_override: bool | None = None) -> Settings:
        raw_db = os.getenv("GTM_DB_PATH", "data/gtm_engine.db")
        db_path = Path(raw_db)
        if not db_path.is_absolute():
            db_path = PROJECT_ROOT / db_path

        env_dry_run = os.getenv("DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}
        dry_run = env_dry_run if dry_run_override is None else dry_run_override

        return cls(
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
            db_path=db_path,
            webhook_secret=os.getenv("WEBHOOK_SECRET", "dev-shared-secret-change-me").strip(),
            alert_webhook_url=os.getenv("ALERT_WEBHOOK_URL", "").strip(),
            dry_run=dry_run,
            output_dir=PROJECT_ROOT / "output",
            hubspot_access_token=os.getenv("HUBSPOT_ACCESS_TOKEN", "").strip(),
        )
