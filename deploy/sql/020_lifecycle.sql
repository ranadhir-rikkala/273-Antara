-- Joiner, mover and leaver: birthright policies, lifecycle events with their steps, and SCIM provisioning.
-- Additive and safe to run on a live database.
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS user_name text;
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS external_id text;
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS email text NOT NULL DEFAULT '';
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS given_name text NOT NULL DEFAULT '';
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS family_name text NOT NULL DEFAULT '';
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
CREATE UNIQUE INDEX IF NOT EXISTS directory_users_user_name_idx ON directory_users (lower(user_name))
    WHERE user_name IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS directory_users_external_id_idx ON directory_users (external_id)
    WHERE external_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS birthright_policies (
    policy_id text PRIMARY KEY,
    department text NOT NULL DEFAULT '',
    group_name text NOT NULL DEFAULT '',
    resource_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('read', 'write')),
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (department <> '' OR group_name <> '')
);

INSERT INTO birthright_policies (policy_id, department, group_name, resource_id, role, description) VALUES
    ('finance-reports-read', 'Finance', '', 'finance-reports', 'read', 'Finance reads the quarter-close workbooks'),
    ('finance-analytics-read', 'Finance', '', 'analytics-sandbox', 'read', 'Finance reports on product metrics'),
    ('engineering-artifacts-read', 'Engineering', '', 'eng-artifacts', 'read', 'Engineers pull signed builds'),
    ('engineering-apps-read', 'Engineering', '', 'k8s-northwind-apps', 'read', 'Engineers watch the app namespace'),
    ('engineering-analytics-read', 'Engineering', '', 'analytics-sandbox', 'read', 'Engineers read product metrics'),
    ('sales-crm-read', 'Sales', '', 'crm', 'read', 'Sales reads customer records'),
    ('employees-wiki-read', '', 'employees', 'confluence', 'read', 'Every employee reads the wiki')
ON CONFLICT (policy_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS lifecycle_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('joiner', 'mover', 'leaver')),
    status text NOT NULL DEFAULT 'RUNNING',
    actor_id text NOT NULL,
    source text NOT NULL DEFAULT 'people',
    reason text NOT NULL DEFAULT '',
    summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS lifecycle_events_user_idx ON lifecycle_events (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS lifecycle_events_recent_idx ON lifecycle_events (created_at DESC);

CREATE TABLE IF NOT EXISTS lifecycle_steps (
    event_id uuid NOT NULL REFERENCES lifecycle_events (event_id) ON DELETE CASCADE,
    step_key text NOT NULL,
    title text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, step_key)
);

CREATE TABLE IF NOT EXISTS scim_groups (
    group_id text PRIMARY KEY,
    display_name text NOT NULL,
    external_id text,
    role text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS scim_groups_name_idx ON scim_groups (lower(display_name));

CREATE TABLE IF NOT EXISTS scim_group_members (
    group_id text NOT NULL REFERENCES scim_groups (group_id) ON DELETE CASCADE,
    user_id text NOT NULL,
    PRIMARY KEY (group_id, user_id)
);

INSERT INTO scim_groups (group_id, display_name, role)
SELECT name, name, name FROM unnest(ARRAY[
    'employees', 'contractors', 'service-desk', 'managers', 'security-leads', 'operators', 'people-ops',
    'executives', 'auditors'
]) AS name
ON CONFLICT (group_id) DO NOTHING;
