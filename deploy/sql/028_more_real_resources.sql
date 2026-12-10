-- The production and payroll databases are real BigQuery datasets and the bastion is a real (stopped) VM,
-- all made by scripts/gcp-resources.sh. Every other resource stays simulated and says so.
-- Additive and safe to run on a live database.
UPDATE resources AS r SET connector = p.connector, locator = p.locator, description = p.description
FROM (VALUES
    ('prod-db', 'bigquery', 'antara-273-gke/prod_db/customers',
     'BigQuery dataset with a copy of the production customer records'),
    ('payroll-db', 'bigquery', 'antara-273-gke/payroll_db/salaries',
     'BigQuery dataset with salaries; every grant is a real dataset role'),
    ('vm-bastion', 'compute', 'antara-273-gke/us-central1-a/bastion-01',
     'e2-micro VM with OS Login, kept stopped; read gives login, write gives sudo')
) AS p (resource_id, connector, locator, description)
WHERE r.resource_id = p.resource_id;

UPDATE resources
SET description = ltrim(description || ' Simulated: Antara records the grant but changes no live system.')
WHERE connector = 'simulated' AND position('Simulated:' IN description) = 0;
