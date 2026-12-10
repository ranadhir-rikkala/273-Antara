-- Access governance: the governance agent's recommendations, drift findings, separation-of-duties policy,
-- recorded use of grants and access review campaigns. Additive and safe to run on a live database.
CREATE TABLE IF NOT EXISTS governance_scans (
    scan_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    trigger text NOT NULL DEFAULT 'schedule',
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    stats jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS governance_scans_recent_idx ON governance_scans (started_at DESC);

CREATE TABLE IF NOT EXISTS governance_recommendations (
    recommendation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    fingerprint text NOT NULL,
    kind text NOT NULL,
    category text NOT NULL DEFAULT 'access' CHECK (category IN ('access', 'drift')),
    severity text NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    action text NOT NULL,
    status text NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN', 'ACCEPTED', 'DISMISSED', 'AUTO_APPLIED', 'RESOLVED', 'FAILED')),
    grant_id text,
    holder_id text,
    resource_id text,
    system text,
    role text,
    title text NOT NULL,
    summary text NOT NULL,
    explanation text,
    explained_by text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    scan_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    decided_by text,
    decided_at timestamptz,
    decision_note text,
    outcome jsonb
);
CREATE UNIQUE INDEX IF NOT EXISTS governance_recommendations_open_idx ON governance_recommendations (fingerprint)
    WHERE status = 'OPEN';
CREATE INDEX IF NOT EXISTS governance_recommendations_status_idx
    ON governance_recommendations (status, category, created_at DESC);
CREATE INDEX IF NOT EXISTS governance_recommendations_fingerprint_idx
    ON governance_recommendations (fingerprint, decided_at DESC);

CREATE TABLE IF NOT EXISTS sod_rules (
    rule_id text PRIMARY KEY,
    name text NOT NULL,
    left_entitlement text NOT NULL,
    right_entitlement text NOT NULL,
    severity text NOT NULL DEFAULT 'high' CHECK (severity IN ('low', 'medium', 'high')),
    rationale text NOT NULL DEFAULT '',
    enabled boolean NOT NULL DEFAULT true
);

INSERT INTO sod_rules (rule_id, name, left_entitlement, right_entitlement, severity, rationale) VALUES
    ('ledger-write-payroll', 'Ledger write with payroll access', 'grant:finance-ledger:write', 'grant:payroll-db:any',
     'high', 'One person could pay someone and book the entry that hides it.'),
    ('ledger-write-payments-publish', 'Ledger write with payment publishing', 'grant:finance-ledger:write',
     'grant:payments-events:write', 'high', 'One person could send a payment and record it in the ledger.'),
    ('prod-db-write-approver', 'Production database write and its approver', 'grant:prod-db:write',
     'approver:prod-db', 'high', 'A person who changes production data should not approve access to it.'),
    ('prod-admin-security-lead', 'Production admin and security exceptions', 'grant:gcp-antara-prod:write',
     'group:security-leads', 'medium', 'Running production and granting security exceptions should be split.')
ON CONFLICT (rule_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS access_usage (
    grant_id text NOT NULL,
    source text NOT NULL,
    last_used_at timestamptz NOT NULL,
    PRIMARY KEY (grant_id, source)
);

CREATE TABLE IF NOT EXISTS access_reviews (
    review_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    department text,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    deadline timestamptz NOT NULL,
    auto_revoke boolean NOT NULL DEFAULT true,
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    closed_at timestamptz,
    closed_by text
);
CREATE INDEX IF NOT EXISTS access_reviews_recent_idx ON access_reviews (created_at DESC);

CREATE TABLE IF NOT EXISTS access_review_items (
    item_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id uuid NOT NULL REFERENCES access_reviews (review_id) ON DELETE CASCADE,
    grant_id text NOT NULL,
    holder_id text NOT NULL,
    reviewer_id text,
    system text NOT NULL,
    role text NOT NULL,
    resource_id text,
    granted_at timestamptz,
    expires_at timestamptz,
    decision text CHECK (decision IN ('keep', 'revoke', 'read')),
    decided_by text,
    decided_at timestamptz,
    note text,
    outcome text,
    UNIQUE (review_id, grant_id)
);
CREATE INDEX IF NOT EXISTS access_review_items_review_idx ON access_review_items (review_id, holder_id);
