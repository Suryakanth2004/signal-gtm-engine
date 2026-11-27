-- Audit & Deduplication Queries for CRM Hygiene

-- 1. Rank records per normalized domain to identify stale duplicates in a raw staging table
-- (Useful when migrating a legacy CRM export before enforcing UNIQUE(domain))
WITH ranked_accounts AS (
    SELECT
        id,
        LOWER(TRIM(domain)) AS canonical_domain,
        company_name,
        employee_count,
        updated_at,
        ROW_NUMBER() OVER (
            PARTITION BY LOWER(TRIM(domain))
            ORDER BY updated_at DESC, COALESCE(employee_count, 0) DESC, id DESC
        ) AS row_num
    FROM accounts
)
SELECT *
FROM ranked_accounts
WHERE row_num > 1;

-- 2. Buying-committee coverage report per account (shows accounts missing a Security Lead or Economic Buyer)
SELECT
    a.domain,
    a.company_name,
    a.assigned_region,
    COUNT(c.id) AS contact_count,
    SUM(CASE WHEN c.committee_role = 'Economic Buyer' THEN 1 ELSE 0 END) AS economic_buyers,
    SUM(CASE WHEN c.committee_role = 'Security Lead' THEN 1 ELSE 0 END) AS security_leads
FROM accounts a
LEFT JOIN contacts c ON c.account_id = a.id
GROUP BY a.id
ORDER BY a.icp_score DESC, contact_count DESC;

-- 3. Top actionable accounts with their detected signals and AI urgency tier
SELECT
    a.domain,
    a.company_name,
    a.country_code,
    a.assigned_rep,
    a.icp_score,
    b.urgency_tier,
    b.recommended_frameworks,
    COUNT(s.id) AS signal_count
FROM accounts a
LEFT JOIN ai_briefs b ON b.account_id = a.id
LEFT JOIN intent_signals s ON s.account_id = a.id
GROUP BY a.id
ORDER BY a.icp_score DESC;
