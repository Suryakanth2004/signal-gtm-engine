"""GTM Command Center dashboard data loader and self-contained web UI."""

from __future__ import annotations

import sqlite3
from typing import Any

from gtm_engine.db import fetch_actionable_accounts, get_unresolved_dlq


def get_dashboard_data(conn: sqlite3.Connection) -> dict[str, Any]:
    """Build KPI metrics, enriched accounts, and unresolved DLQ entries for the web UI."""
    accounts = fetch_actionable_accounts(conn, min_score=0)
    dlq_rows = [dict(row) for row in get_unresolved_dlq(conn)]

    total_accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    total_contacts = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
    total_signals = conn.execute("SELECT COUNT(*) FROM intent_signals").fetchone()[0]
    total_cost = conn.execute("SELECT COALESCE(SUM(token_cost_usd), 0.0) FROM ai_briefs").fetchone()[0]

    hot_count = sum(1 for a in accounts if a.get("urgency_tier") == "HOT")
    warm_count = sum(1 for a in accounts if a.get("urgency_tier") == "WARM")
    nurture_count = sum(1 for a in accounts if a.get("urgency_tier") == "NURTURE")

    return {
        "kpis": {
            "total_accounts": int(total_accounts),
            "enriched_accounts": len(accounts),
            "hot_count": hot_count,
            "warm_count": warm_count,
            "nurture_count": nurture_count,
            "total_contacts": int(total_contacts),
            "total_signals": int(total_signals),
            "unresolved_dlq": len(dlq_rows),
            "total_llm_cost_usd": round(float(total_cost), 6),
        },
        "accounts": accounts,
        "dlq": dlq_rows,
    }


def render_dashboard_html() -> str:
    """Return a clean, interactive single-page GTM Command Center UI."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Signal GTM Engine — Command Center</title>
  <style>
    :root {
      --bg: #0b1120;
      --panel: #111827;
      --panel-alt: #1e293b;
      --border: #263248;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --hot: #ef4444;
      --warm: #f59e0b;
      --nurture: #64748b;
      --ok: #10b981;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    header {
      padding: 20px 28px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      background: #0f172a;
    }
    header h1 { margin: 0; font-size: 20px; letter-spacing: -0.02em; }
    header p { margin: 2px 0 0; color: var(--muted); font-size: 13px; }
    .header-actions { display: flex; gap: 10px; align-items: center; }
    .btn {
      background: var(--panel-alt);
      color: var(--text);
      border: 1px solid var(--border);
      padding: 8px 14px;
      border-radius: 8px;
      cursor: pointer;
      font-size: 13px;
      font-weight: 600;
      text-decoration: none;
    }
    .btn:hover { border-color: var(--accent); color: var(--accent); }
    .btn-primary { background: #0284c7; border-color: #0284c7; color: #fff; }
    .btn-primary:hover { background: #0369a1; color: #fff; }
    main { max-width: 1380px; margin: 0 auto; padding: 24px 28px 48px; }
    .kpis {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }
    .kpi {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
    }
    .kpi-label { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
    .kpi-value { font-size: 26px; font-weight: 700; margin-top: 6px; }
    .controls {
      display: flex;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 18px;
      align-items: center;
    }
    input, select {
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 12px;
      font-size: 13px;
    }
    input { min-width: 260px; flex: 1; max-width: 380px; }
    .layout {
      display: grid;
      grid-template-columns: 1.45fr 1fr;
      gap: 20px;
      align-items: start;
    }
    @media (max-width: 1024px) { .layout { grid-template-columns: 1fr; } }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      overflow: hidden;
    }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 12px 14px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; font-size: 12px; text-transform: uppercase; background: #0f172a; }
    tbody tr { cursor: pointer; transition: background 0.15s; }
    tbody tr:hover, tbody tr.active { background: var(--panel-alt); }
    .badge {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
    }
    .badge-HOT { background: rgba(239, 68, 68, 0.18); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.4); }
    .badge-WARM { background: rgba(245, 158, 11, 0.18); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.4); }
    .badge-NURTURE { background: rgba(100, 116, 139, 0.25); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.35); }
    .tag {
      display: inline-block;
      background: #1e293b;
      border: 1px solid var(--border);
      color: #cbd5e1;
      padding: 2px 7px;
      border-radius: 6px;
      font-size: 11px;
      margin: 2px 4px 2px 0;
    }
    .detail-body { padding: 20px; }
    .detail-body h2 { margin: 0 0 4px; font-size: 18px; }
    .detail-sub { color: var(--muted); font-size: 13px; margin-bottom: 16px; }
    .section-title {
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--accent);
      margin: 16px 0 6px;
      font-weight: 700;
    }
    .opener-box {
      background: #0f172a;
      border: 1px solid var(--border);
      border-left: 3px solid var(--accent);
      border-radius: 8px;
      padding: 12px;
      font-size: 13px;
    }
    .list-clean { list-style: none; padding: 0; margin: 0; font-size: 13px; }
    .list-clean li { padding: 6px 0; border-bottom: 1px dashed var(--border); }
    .list-clean li:last-child { border-bottom: none; }
    .dlq-panel { margin-top: 24px; }
    .dlq-header {
      padding: 14px 18px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      background: #0f172a;
    }
    .muted { color: var(--muted); }
    .ok-pill { color: var(--ok); font-weight: 600; font-size: 12px; }
    .miss-pill { color: #fca5a5; font-weight: 600; font-size: 12px; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Signal GTM Engine — Command Center</h1>
      <p>Automated European compliance intelligence, buying committees, and rep alerts</p>
    </div>
    <div class="header-actions">
      <a class="btn" href="/docs" target="_blank">API Docs</a>
      <button class="btn" onclick="loadDashboard()">Refresh</button>
    </div>
  </header>

  <main>
    <section class="kpis" id="kpis"></section>

    <div class="controls">
      <input id="searchBox" type="search" placeholder="Search company, domain, or industry..." oninput="renderTable()" />
      <select id="regionFilter" onchange="renderTable()">
        <option value="ALL">All Regions</option>
        <option value="DACH">DACH</option>
        <option value="EU">EU</option>
        <option value="UK">UK</option>
      </select>
      <select id="tierFilter" onchange="renderTable()">
        <option value="ALL">All Urgency Tiers</option>
        <option value="HOT">HOT</option>
        <option value="WARM">WARM</option>
        <option value="NURTURE">NURTURE</option>
      </select>
    </div>

    <div class="layout">
      <div class="card">
        <table>
          <thead>
            <tr>
              <th>Company</th>
              <th>Region / Owner</th>
              <th>Trust Center</th>
              <th>Score</th>
              <th>Tier</th>
            </tr>
          </thead>
          <tbody id="accountsTable"></tbody>
        </table>
      </div>

      <div class="card" id="detailCard">
        <div class="detail-body muted">Select an account to inspect its buying committee, live signals, and BDR opener.</div>
      </div>
    </div>

    <div class="card dlq-panel">
      <div class="dlq-header">
        <div>
          <strong>Dead-Letter Queue (Quarantined Failures)</strong>
          <span class="muted" id="dlqCountLabel" style="margin-left:8px;font-size:12px;"></span>
        </div>
        <button class="btn btn-primary" id="replayBtn" onclick="replayDlq()">Replay DLQ</button>
      </div>
      <table>
        <thead>
          <tr>
            <th>Stage</th>
            <th>Domain / Entity</th>
            <th>Error Type</th>
            <th>Message</th>
            <th>Retries</th>
          </tr>
        </thead>
        <tbody id="dlqTable"></tbody>
      </table>
    </div>
  </main>

  <script>
    let state = { kpis: {}, accounts: [], dlq: [] };
    let selectedDomain = null;

    function esc(value) {
      return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    async function loadDashboard() {
      const res = await fetch("/api/dashboard");
      state = await res.json();
      renderKpis();
      renderTable();
      renderDlq();
    }

    function renderKpis() {
      const k = state.kpis || {};
      const items = [
        ["Unique Accounts", k.total_accounts ?? 0],
        ["HOT Accounts", k.hot_count ?? 0],
        ["Buying Contacts", k.total_contacts ?? 0],
        ["Signals Detected", k.total_signals ?? 0],
        ["DLQ Quarantined", k.unresolved_dlq ?? 0],
        ["LLM Spend (USD)", "$" + Number(k.total_llm_cost_usd ?? 0).toFixed(4)],
      ];
      document.getElementById("kpis").innerHTML = items.map(([label, val]) => `
        <div class="kpi">
          <div class="kpi-label">${esc(label)}</div>
          <div class="kpi-value">${esc(val)}</div>
        </div>
      `).join("");
    }

    function filteredAccounts() {
      const q = document.getElementById("searchBox").value.trim().toLowerCase();
      const region = document.getElementById("regionFilter").value;
      const tier = document.getElementById("tierFilter").value;
      return (state.accounts || []).filter(a => {
        if (region !== "ALL" && a.assigned_region !== region) return false;
        if (tier !== "ALL" && a.urgency_tier !== tier) return false;
        if (q) {
          const hay = `${a.company_name} ${a.domain} ${a.industry || ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
    }

    function renderTable() {
      const rows = filteredAccounts();
      const tbody = document.getElementById("accountsTable");
      if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="muted">No matching accounts. Run the pipeline first to populate data.</td></tr>`;
        return;
      }
      if (!selectedDomain || !rows.some(r => r.domain === selectedDomain)) {
        selectedDomain = rows[0].domain;
      }
      tbody.innerHTML = rows.map(a => `
        <tr class="${a.domain === selectedDomain ? "active" : ""}" onclick="selectAccount('${esc(a.domain)}')">
          <td>
            <strong>${esc(a.company_name)}</strong><br/>
            <span class="muted">${esc(a.domain)}</span>
          </td>
          <td>${esc(a.assigned_region)} (${esc(a.country_code || "-")})<br/><span class="muted">${esc(a.assigned_rep)}</span></td>
          <td>${a.has_trust_center ? '<span class="ok-pill">Public</span>' : '<span class="miss-pill">Missing</span>'}</td>
          <td><strong>${esc(a.icp_score)}</strong>/100</td>
          <td><span class="badge badge-${esc(a.urgency_tier)}">${esc(a.urgency_tier)}</span></td>
        </tr>
      `).join("");

      const active = rows.find(r => r.domain === selectedDomain);
      if (active) renderDetail(active);
    }

    function selectAccount(domain) {
      selectedDomain = domain;
      renderTable();
    }

    function renderDetail(a) {
      const frameworks = (a.recommended_frameworks || []).map(f => `<span class="tag">${esc(f)}</span>`).join("");
      const contacts = (a.contacts || []).map(c => `
        <li>
          <strong>${esc(c.full_name || c.email)}</strong> — ${esc(c.job_title || "Unknown")}
          <span class="tag">${esc(c.committee_role)}</span>
          <div class="muted">${esc(c.email)}</div>
        </li>
      `).join("") || "<li class='muted'>No contacts mapped</li>";

      const signals = (a.signals || []).map(s => `
        <li>
          <span class="tag">${esc(s.signal_type)}</span>
          <span class="muted">(${esc(s.signal_source)})</span><br/>
          ${esc(s.evidence)}
        </li>
      `).join("") || "<li class='muted'>No signals recorded</li>";

      document.getElementById("detailCard").innerHTML = `
        <div class="detail-body">
          <h2>${esc(a.company_name)} <span class="badge badge-${esc(a.urgency_tier)}">${esc(a.urgency_tier)}</span></h2>
          <div class="detail-sub">${esc(a.domain)} · ${esc(a.industry || "B2B")} · ${esc(a.employee_count || "?")} employees · Model: ${esc(a.model_used)}</div>

          <div class="section-title">Recommended Compliance Frameworks</div>
          <div>${frameworks}</div>

          <div class="section-title">Why Now</div>
          <div>${esc(a.why_now_summary)}</div>

          <div class="section-title">Suggested BDR Opener</div>
          <div class="opener-box" id="openerText">${esc(a.bdr_opener)}</div>
          <button class="btn" style="margin-top:8px;" onclick="copyOpener()">Copy Opener</button>

          <div class="section-title">Buying Committee</div>
          <ul class="list-clean">${contacts}</ul>

          <div class="section-title">Observed Signals</div>
          <ul class="list-clean">${signals}</ul>
        </div>
      `;
    }

    async function copyOpener() {
      const text = document.getElementById("openerText")?.innerText || "";
      if (text && navigator.clipboard) {
        await navigator.clipboard.writeText(text);
      }
    }

    function renderDlq() {
      const dlq = state.dlq || [];
      document.getElementById("dlqCountLabel").textContent = `${dlq.length} unresolved`;
      const tbody = document.getElementById("dlqTable");
      if (!dlq.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="muted">Zero unresolved failures in Dead-Letter Queue.</td></tr>`;
        return;
      }
      tbody.innerHTML = dlq.map(d => `
        <tr>
          <td><span class="tag">${esc(d.stage)}</span></td>
          <td><strong>${esc(d.entity_key)}</strong></td>
          <td>${esc(d.error_type)}</td>
          <td class="muted">${esc(d.error_message)}</td>
          <td>${esc(d.retry_count)}</td>
        </tr>
      `).join("");
    }

    async function replayDlq() {
      const btn = document.getElementById("replayBtn");
      btn.disabled = true;
      btn.textContent = "Replaying...";
      try {
        await fetch("/api/replay-dlq", { method: "POST" });
        await loadDashboard();
      } finally {
        btn.disabled = false;
        btn.textContent = "Replay DLQ";
      }
    }

    loadDashboard();
  </script>
</body>
</html>
"""
