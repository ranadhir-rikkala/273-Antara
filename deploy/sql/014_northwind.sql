-- Northwind Ledger: the demo company, its cloud identities and the real resources Antara grants.
-- Additive and safe to run on a live database; existing people keep any roles they gained.
ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS cloud_principal text NOT NULL DEFAULT '';
ALTER TABLE resources ADD COLUMN IF NOT EXISTS locator text NOT NULL DEFAULT '';
ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS connector text;
ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS locator text;
ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS principal text;
ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS binding text;
CREATE INDEX IF NOT EXISTS access_grants_live_binding_idx ON access_grants (connector, locator, principal, role)
    WHERE revoked_at IS NULL;

INSERT INTO directory_users (user_id, display_name, title, department, manager_id, groups, cloud_principal) VALUES
    ('maya', 'Maya Chen', 'Chief Executive Officer', 'Executive', NULL, '{employees,managers,executives}', 'persona-maya'),
    ('uma', 'Uma Rao', 'General Counsel', 'Executive', 'maya', '{employees,auditors}', 'persona-uma'),
    ('dave', 'Dave Okafor', 'Chief Information Security Officer', 'Security', 'maya', '{employees,managers,security-leads,executives}', 'persona-dave'),
    ('priya', 'Priya Nair', 'Security engineer', 'Security', 'dave', '{employees,security-leads}', 'persona-priya'),
    ('tom', 'Tom Becker', 'IT manager', 'IT', 'dave', '{employees,managers,service-desk}', 'persona-tom'),
    ('sam', 'Sam Diaz', 'Service desk agent', 'IT', 'tom', '{employees,service-desk}', 'persona-sam'),
    ('kim', 'Kim Lee', 'Service desk agent', 'IT', 'tom', '{employees,service-desk}', 'persona-kim'),
    ('ravi', 'Ravi Menon', 'VP Engineering', 'Engineering', 'maya', '{employees,managers,executives}', 'persona-ravi'),
    ('carol', 'Carol Smith', 'Engineering manager, Platform', 'Engineering', 'ravi', '{employees,managers}', 'persona-carol'),
    ('jun', 'Jun Park', 'Engineering manager, Product', 'Engineering', 'ravi', '{employees,managers}', 'persona-jun'),
    ('alice', 'Alice Wong', 'Backend engineer', 'Engineering', 'carol', '{employees}', 'persona-alice'),
    ('erin', 'Erin Walsh', 'Site reliability engineer', 'Engineering', 'carol', '{employees,operators}', 'persona-erin'),
    ('omar', 'Omar Haddad', 'Site reliability engineer', 'Engineering', 'carol', '{employees,operators}', 'persona-omar'),
    ('leo', 'Leo Martin', 'Backend engineer', 'Engineering', 'carol', '{employees}', 'persona-leo'),
    ('bob', 'Bob Taylor', 'Frontend contractor', 'Engineering', 'jun', '{contractors}', 'persona-bob'),
    ('li', 'Li Wei', 'Frontend engineer', 'Engineering', 'jun', '{employees}', 'persona-li'),
    ('noah', 'Noah Kim', 'Mobile engineer', 'Engineering', 'jun', '{employees}', 'persona-noah'),
    ('zoe', 'Zoe Adams', 'Data engineer', 'Engineering', 'jun', '{employees}', 'persona-zoe'),
    ('fiona', 'Fiona Clarke', 'Chief Financial Officer', 'Finance', 'maya', '{employees,managers,executives}', 'persona-fiona'),
    ('grace', 'Grace Liu', 'Financial controller', 'Finance', 'fiona', '{employees,managers}', 'persona-grace'),
    ('frank', 'Frank Moore', 'Finance analyst', 'Finance', 'grace', '{employees}', 'persona-frank'),
    ('owen', 'Owen Price', 'Accounts payable specialist', 'Finance', 'grace', '{employees}', 'persona-owen'),
    ('helen', 'Helen Brooks', 'Head of People', 'People', 'maya', '{employees,managers,people-ops}', 'persona-helen'),
    ('ivan', 'Ivan Petrov', 'People partner', 'People', 'helen', '{employees,people-ops}', 'persona-ivan'),
    ('sofia', 'Sofia Rossi', 'VP Sales', 'Sales', 'maya', '{employees,managers,executives}', 'persona-sofia'),
    ('mike', 'Mike Ross', 'Account executive', 'Sales', 'sofia', '{employees}', 'persona-mike'),
    ('rita', 'Rita Gomez', 'Account executive', 'Sales', 'sofia', '{employees}', 'persona-rita'),
    ('paul', 'Paul Young', 'Customer success manager', 'Sales', 'sofia', '{employees}', 'persona-paul'),
    ('quinn', 'Quinn Hart', 'Sales contractor', 'Sales', 'sofia', '{contractors}', 'persona-quinn')
ON CONFLICT (user_id) DO UPDATE SET
    display_name = EXCLUDED.display_name,
    title = EXCLUDED.title,
    department = EXCLUDED.department,
    manager_id = EXCLUDED.manager_id,
    groups = ARRAY(SELECT DISTINCT unnest(directory_users.groups || EXCLUDED.groups) ORDER BY 1),
    cloud_principal = EXCLUDED.cloud_principal;

UPDATE directory_users SET cloud_principal = cloud_principal || '@antara-273-gke.iam.gserviceaccount.com'
WHERE cloud_principal LIKE 'persona-%' AND cloud_principal NOT LIKE '%@%';

INSERT INTO resources (resource_id, name, kind, risk, aliases, auto_approve_read, owner_group, connector, description, locator) VALUES
    ('finance-reports', 'Finance reports bucket', 'file-share', 'medium', '{finance reports,finance share,finance folder,finance bucket}', false, 'managers', 'gcs', 'Cloud Storage bucket with the quarter-close workbooks', 'antara-273-gke-finance-reports'),
    ('eng-artifacts', 'Engineering artifacts bucket', 'file-share', 'low', '{eng artifacts,build artifacts,artifacts bucket}', true, 'managers', 'gcs', 'Cloud Storage bucket with signed build outputs', 'antara-273-gke-eng-artifacts'),
    ('finance-ledger', 'Finance ledger (BigQuery)', 'database', 'high', '{finance ledger,general ledger,ledger}', false, 'security-leads', 'bigquery', 'BigQuery dataset with every booked transaction', 'antara-273-gke/finance_ledger/transactions'),
    ('analytics-sandbox', 'Analytics sandbox (BigQuery)', 'database', 'low', '{analytics sandbox,bigquery sandbox,analytics}', true, 'managers', 'bigquery', 'BigQuery dataset with product metrics for reporting', 'antara-273-gke/analytics_sandbox/daily_signups'),
    ('vm-build-runner', 'VM build-runner-01', 'vm', 'medium', '{build runner,build-runner,runner vm,build server}', false, 'managers', 'compute', 'e2-micro Linux VM with OS Login; write gives sudo', 'antara-273-gke/us-central1-a/build-runner-01'),
    ('payments-events', 'Payments events topic', 'messaging', 'medium', '{payments events,payments topic,pubsub,pub/sub}', false, 'managers', 'pubsub', 'Pub/Sub topic that carries payment events', 'projects/antara-273-gke/topics/payments-events'),
    ('gke-antara', 'Kubernetes namespace antara', 'kubernetes', 'medium', '{kubernetes,k8s,gke,cluster,namespace}', false, 'operators', 'kubernetes', 'The antara namespace on the GKE cluster', 'antara')
ON CONFLICT (resource_id) DO UPDATE SET
    name = EXCLUDED.name,
    kind = EXCLUDED.kind,
    risk = EXCLUDED.risk,
    aliases = EXCLUDED.aliases,
    auto_approve_read = EXCLUDED.auto_approve_read,
    owner_group = EXCLUDED.owner_group,
    connector = EXCLUDED.connector,
    description = EXCLUDED.description,
    locator = EXCLUDED.locator;
