"""CRM write-back adapter interface with HubSpot CRM v3 implementation and offline audit log."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from gtm_engine.signals import RateLimitError


class CRMAdapter(Protocol):
    """Contract for pushing enriched account intelligence back into a source-of-truth CRM."""

    def sync_account(self, account: dict[str, Any]) -> dict[str, str]:
        """Upsert an account record in the CRM and return sync status metadata."""


def build_hubspot_company_properties(account: dict[str, Any]) -> dict[str, Any]:
    """Map an enriched account + AI brief into standard HubSpot CRM v3 company properties."""
    frameworks = ", ".join(account.get("recommended_frameworks", []))
    note_summary = (
        f"[Signal GTM Engine] Tier: {account.get('urgency_tier')} | "
        f"ICP Score: {account.get('icp_score')}/100 | "
        f"Owner: {account.get('assigned_rep')} | "
        f"Frameworks: {frameworks} | "
        f"Trust Center: {'Yes' if account.get('has_trust_center') else 'Missing'} | "
        f"Why Now: {account.get('why_now_summary')}"
    )
    props: dict[str, Any] = {
        "name": account["company_name"],
        "domain": account["domain"],
        "description": note_summary[:1000],
    }
    if account.get("country_code"):
        props["country"] = account["country_code"]
    if account.get("industry"):
        props["industry"] = account["industry"]
    if account.get("employee_count") is not None:
        props["numberofemployees"] = str(account["employee_count"])
    return props


class HubSpotCRMAdapter:
    """Push deduplicated, scored accounts back to HubSpot CRM v3 via Private App token."""

    BASE_URL = "https://api.hubapi.com"

    def __init__(self, access_token: str, *, client: httpx.Client | None = None) -> None:
        if not access_token:
            raise ValueError("HUBSPOT_ACCESS_TOKEN is required for HubSpotCRMAdapter")
        self._headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        self._client = client

    @retry(
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError, RateLimitError)),
        wait=wait_exponential_jitter(multiplier=0.5, max=8.0),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _request(self, client: httpx.Client, method: str, path: str, json_body: dict[str, Any]) -> httpx.Response:
        resp = client.request(method, f"{self.BASE_URL}{path}", headers=self._headers, json=json_body, timeout=8.0)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RateLimitError(f"HubSpot transient HTTP {resp.status_code} on {path}")
        resp.raise_for_status()
        return resp

    def sync_account(self, account: dict[str, Any]) -> dict[str, str]:
        """Search HubSpot by canonical domain, then PATCH existing company or POST new company."""
        props = build_hubspot_company_properties(account)
        owns_client = self._client is None
        active_client = self._client or httpx.Client()

        try:
            search_resp = self._request(
                active_client,
                "POST",
                "/crm/v3/objects/companies/search",
                {
                    "filterGroups": [
                        {
                            "filters": [
                                {"propertyName": "domain", "operator": "EQ", "value": account["domain"]}
                            ]
                        }
                    ],
                    "limit": 1,
                },
            )
            results = search_resp.json().get("results", [])
            if results:
                company_id = str(results[0]["id"])
                self._request(
                    active_client,
                    "PATCH",
                    f"/crm/v3/objects/companies/{company_id}",
                    {"properties": props},
                )
                return {"action": "updated", "crm_id": company_id, "domain": account["domain"]}

            create_resp = self._request(
                active_client,
                "POST",
                "/crm/v3/objects/companies",
                {"properties": props},
            )
            company_id = str(create_resp.json()["id"])
            return {"action": "created", "crm_id": company_id, "domain": account["domain"]}
        finally:
            if owns_client:
                active_client.close()


class DryRunCRMAdapter:
    """Offline CRM adapter that writes exact HubSpot-ready upsert payloads to output/."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.records: list[dict[str, Any]] = []

    def sync_account(self, account: dict[str, Any]) -> dict[str, str]:
        payload = {
            "target_crm": "hubspot_v3",
            "domain": account["domain"],
            "properties": build_hubspot_company_properties(account),
        }
        self.records.append(payload)
        return {"action": "dry_run_queued", "crm_id": "dry-run", "domain": account["domain"]}

    def flush(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "crm_sync_payloads.json").write_text(
            json.dumps(self.records, indent=2),
            encoding="utf-8",
        )
