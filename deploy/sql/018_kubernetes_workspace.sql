-- Kubernetes grants go to the Northwind app namespace. Antara's own namespace holds the grantor key and is never grantable.
UPDATE resources SET resource_id = 'k8s-northwind-apps', name = 'Kubernetes namespace northwind-apps',
    aliases = '{kubernetes,k8s,gke,cluster,namespace,northwind-apps}', locator = 'northwind-apps',
    description = 'The Northwind application namespace on the GKE cluster'
WHERE resource_id = 'gke-antara'
    AND NOT EXISTS (SELECT 1 FROM resources WHERE resource_id = 'k8s-northwind-apps');
DELETE FROM resources WHERE resource_id = 'gke-antara';

-- Real cloud data is for the teams that work with it; the service desk and IT get none by default.
UPDATE resources SET read_audience = '{dept:Engineering,dept:Finance,dept:Sales,dept:Executive}'
WHERE resource_id = 'analytics-sandbox';
