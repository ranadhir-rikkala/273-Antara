-- The people directory (local, or synced from Active Directory) and the role changes that go through approval.
-- Additive and safe to run on a live database.
CREATE TABLE IF NOT EXISTS directory_users (
    user_id text PRIMARY KEY,
    display_name text NOT NULL,
    title text NOT NULL DEFAULT '',
    department text NOT NULL DEFAULT '',
    manager_id text,
    groups text[] NOT NULL DEFAULT '{}',
    source text NOT NULL DEFAULT 'local',
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS role_changes (
    change_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id text NOT NULL REFERENCES directory_users (user_id),
    add_groups text[] NOT NULL DEFAULT '{}',
    remove_groups text[] NOT NULL DEFAULT '{}',
    reason text NOT NULL DEFAULT '',
    requested_by text NOT NULL,
    status text NOT NULL,
    decided_by text,
    decided_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS role_changes_status_idx ON role_changes (status, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS role_changes_one_pending_idx ON role_changes (user_id) WHERE status = 'PENDING';

INSERT INTO directory_users (user_id, display_name, title, department, manager_id, groups) VALUES
    ('dave', 'Dave', 'Security lead', 'Security', NULL, '{employees,security-leads}'),
    ('carol', 'Carol', 'IT manager', 'IT', 'dave', '{employees,managers}'),
    ('erin', 'Erin', 'Site reliability engineer', 'Platform', 'dave', '{employees,operators}'),
    ('sam', 'Sam', 'Service desk agent', 'IT', 'carol', '{employees,service-desk}'),
    ('alice', 'Alice', 'Analyst', 'Finance', 'carol', '{employees}'),
    ('bob', 'Bob', 'Contractor', 'Finance', 'carol', '{contractors}')
ON CONFLICT (user_id) DO NOTHING;
