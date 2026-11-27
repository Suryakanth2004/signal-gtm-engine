"""Territory alert formatting and Slack/Discord/Markdown delivery."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx


def format_account_alert_markdown(account: dict[str, Any]) -> str:
    """Format a single HOT/WARM account intelligence card for sales reps."""
    frameworks = ", ".join(account["recommended_frameworks"])
    contacts_lines = "\n".join(
        f"  - **{c.get('full_name') or c['email']}** — {c.get('job_title') or 'Unknown'} "
        f"*({c.get('committee_role')})* `{c['email']}`"
        for c in account.get("contacts", [])
    ) or "  - No contacts mapped yet"
    signal_lines = "\n".join(
        f"  - `{s['signal_type']}` ({s['signal_source']}): {s['evidence']}"
        for s in account.get("signals", [])
    ) or "  - None"

    return (
        f"### [{account['urgency_tier']}] {account['company_name']} (`{account['domain']}`) — "
        f"Score: {account['icp_score']}/100\n"
        f"- **Owner:** `{account['assigned_rep']}` ({account['assigned_region']} / {account['country_code']})\n"
        f"- **Recommended Frameworks:** {frameworks}\n"
        f"- **Why Now:** {account['why_now_summary']}\n"
        f"- **Suggested BDR Opener:**\n  > {account['bdr_opener']}\n"
        f"- **Buying Committee:**\n{contacts_lines}\n"
        f"- **Observed Signals:**\n{signal_lines}\n"
    )


def send_webhook_alert(webhook_url: str, account: dict[str, Any], client: httpx.Client | None = None) -> None:
    """Push a formatted HOT account alert to Slack or Discord Incoming Webhooks."""
    summary_text = (
        f"**[{account['urgency_tier']}] {account['company_name']} ({account['domain']})** — "
        f"Score {account['icp_score']}/100 | Owner: `{account['assigned_rep']}`\n"
        f"**Frameworks:** {', '.join(account['recommended_frameworks'])}\n"
        f"**Why Now:** {account['why_now_summary']}\n"
        f"**Opener:** {account['bdr_opener']}"
    )
    payload = {"content": summary_text} if "discord.com" in webhook_url else {"text": summary_text}

    owns_client = client is None
    active_client = client or httpx.Client(timeout=6.0)
    try:
        resp = active_client.post(webhook_url, json=payload)
        resp.raise_for_status()
    finally:
        if owns_client:
            active_client.close()


def dispatch_alerts(
    accounts: list[dict[str, Any]],
    *,
    output_dir: Path,
    run_summary: dict[str, Any],
    alert_webhook_url: str = "",
    dry_run: bool = False,
) -> int:
    """Write local rep alert reports and optionally push HOT accounts to Slack/Discord."""
    output_dir.mkdir(parents=True, exist_ok=True)
    hot_accounts = [a for a in accounts if a.get("urgency_tier") == "HOT"]

    timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    sections = [
        f"# Daily Rep Alerts ({timestamp})\n",
        f"Generated {len(hot_accounts)} **HOT** accounts out of {len(accounts)} enriched accounts.\n",
    ]
    for acc in accounts:
        sections.append(format_account_alert_markdown(acc))

    (output_dir / "daily_rep_alerts.md").write_text("\n---\n\n".join(sections), encoding="utf-8")
    (output_dir / "latest_run_summary.json").write_text(
        json.dumps(run_summary, indent=2),
        encoding="utf-8",
    )

    alerts_sent = 0
    if alert_webhook_url and not dry_run:
        for acc in hot_accounts:
            send_webhook_alert(alert_webhook_url, acc)
            alerts_sent += 1
    else:
        alerts_sent = len(hot_accounts)

    return alerts_sent
