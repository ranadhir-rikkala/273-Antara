-- Resource catalog, approval routing and in-app notifications.
-- Additive and safe to run on a live database.
CREATE TABLE IF NOT EXISTS resources (
    resource_id text PRIMARY KEY,
    name text NOT NULL,
    kind text NOT NULL,
    risk text NOT NULL,
    aliases text[] NOT NULL DEFAULT '{}',
    auto_approve_read boolean NOT NULL DEFAULT false,
    owner_group text NOT NULL DEFAULT 'managers',
    connector text NOT NULL DEFAULT 'simulated',
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE approvals ADD COLUMN IF NOT EXISTS approver_id text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS approver_group text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS risk text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS resource_id text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS target text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS route_note text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS auto_approve boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS approvals_approver_idx ON approvals (approver_id) WHERE status = 'PENDING';

CREATE TABLE IF NOT EXISTS notifications (
    notification_id bigserial PRIMARY KEY,
    user_id text NOT NULL,
    kind text NOT NULL,
    title text NOT NULL,
    body text NOT NULL DEFAULT '',
    link text NOT NULL DEFAULT '',
    read_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notifications_user_idx ON notifications (user_id, created_at DESC);

INSERT INTO resources (resource_id, name, kind, risk, aliases, auto_approve_read, owner_group, connector, description) VALUES
    ('prod-db', 'Production database', 'database', 'medium', '{production database,prod-db,prod db,prod database}', false, 'managers', 'simulated', 'Customer-facing PostgreSQL cluster'),
    ('payroll-db', 'Payroll database', 'database', 'high', '{payroll,salary,salaries}', false, 'security-leads', 'simulated', 'Salaries and bank details'),
    ('gcp-antara-prod', 'GCP project antara-prod', 'cloud', 'high', '{gcp,google cloud,cloud console,antara-prod}', false, 'security-leads', 'simulated', 'Production Google Cloud project (IAM role binding)'),
    ('aws-sandbox', 'AWS sandbox account', 'cloud', 'medium', '{aws,amazon web services,sandbox account}', false, 'managers', 'simulated', 'Shared AWS account for experiments'),
    ('analytics-sandbox', 'Analytics sandbox', 'cloud', 'low', '{analytics sandbox,bigquery sandbox,analytics}', true, 'managers', 'simulated', 'Read-only BigQuery datasets for reporting'),
    ('gke-antara', 'Kubernetes namespace antara', 'kubernetes', 'medium', '{kubernetes,k8s,gke,cluster,namespace}', false, 'operators', 'kubernetes', 'The antara namespace on the GKE cluster'),
    ('vm-build-runner', 'VM build-runner-01', 'vm', 'medium', '{build runner,build-runner,runner vm,build server}', false, 'managers', 'simulated', 'Linux VM that runs CI builds'),
    ('vm-bastion', 'VM bastion-01', 'vm', 'high', '{bastion,jump host,jump box}', false, 'security-leads', 'simulated', 'SSH entry point to the private network'),
    ('vpn', 'Corporate VPN', 'network', 'medium', '{vpn,remote access}', false, 'managers', 'simulated', 'Remote network access'),
    ('finance-reports', 'Finance reports share', 'file-share', 'medium', '{finance reports,finance share,finance folder}', false, 'managers', 'simulated', 'Quarterly close workbooks'),
    ('crm', 'CRM', 'saas', 'medium', '{crm,salesforce,customer records}', false, 'managers', 'simulated', 'Customer records'),
    ('jira', 'Jira', 'saas', 'low', '{jira}', true, 'managers', 'simulated', 'Issue tracker'),
    ('confluence', 'Confluence', 'saas', 'low', '{confluence,wiki}', true, 'managers', 'simulated', 'Team wiki'),
    ('github', 'GitHub organization', 'saas', 'medium', '{github,git repository}', false, 'managers', 'simulated', 'Source code'),
    ('jenkins', 'Jenkins', 'saas', 'low', '{jenkins,ci server}', false, 'managers', 'simulated', 'Build server UI')
ON CONFLICT (resource_id) DO NOTHING;
