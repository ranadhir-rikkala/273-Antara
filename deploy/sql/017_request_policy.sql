-- Request policy: who may ask for each role on a resource, and who owns it.
ALTER TABLE resources ADD COLUMN IF NOT EXISTS owner_id text NOT NULL DEFAULT '';
ALTER TABLE resources ADD COLUMN IF NOT EXISTS read_audience text[] NOT NULL DEFAULT '{everyone}';
ALTER TABLE resources ADD COLUMN IF NOT EXISTS write_audience text[] NOT NULL DEFAULT '{everyone}';

UPDATE resources AS r SET owner_id = p.owner_id, owner_group = p.owner_group,
    read_audience = p.read_audience, write_audience = p.write_audience
FROM (VALUES
    ('finance-reports', 'grace', '', '{dept:Finance,dept:Executive,group:auditors}'::text[], '{dept:Finance}'::text[]),
    ('finance-ledger', 'fiona', 'security-leads', '{dept:Finance,group:auditors}', '{dept:Finance}'),
    ('analytics-sandbox', 'zoe', '', '{everyone}', '{dept:Engineering,dept:Finance}'),
    ('eng-artifacts', 'carol', 'operators', '{dept:Engineering}', '{group:operators}'),
    ('vm-build-runner', 'omar', 'operators', '{dept:Engineering}', '{group:operators}'),
    ('payments-events', 'carol', 'operators', '{dept:Engineering}', '{group:operators}'),
    ('gke-antara', 'omar', 'operators', '{dept:Engineering}', '{group:operators}'),
    ('prod-db', 'ravi', 'operators', '{dept:Engineering}', '{group:operators}'),
    ('payroll-db', 'helen', 'security-leads', '{dept:People,dept:Finance}', '{dept:People}'),
    ('gcp-antara-prod', 'dave', 'security-leads', '{group:operators,group:security-leads}', '{group:operators}'),
    ('vm-bastion', 'dave', 'security-leads', '{group:operators,group:security-leads}', '{group:operators}'),
    ('aws-sandbox', 'ravi', 'operators', '{dept:Engineering}', '{dept:Engineering}'),
    ('github', 'ravi', 'operators', '{dept:Engineering,dept:IT}', '{dept:Engineering}'),
    ('jenkins', 'carol', 'operators', '{dept:Engineering}', '{group:operators}'),
    ('jira', 'tom', '', '{everyone}', '{everyone}'),
    ('confluence', 'tom', '', '{everyone}', '{everyone}'),
    ('vpn', 'tom', '', '{everyone}', '{dept:IT}'),
    ('crm', 'sofia', '', '{dept:Sales,dept:Executive}', '{dept:Sales}')
) AS p (resource_id, owner_id, owner_group, read_audience, write_audience)
WHERE r.resource_id = p.resource_id;
