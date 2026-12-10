#!/usr/bin/env sh
# Applies the schema files that are safe to run on a live database (idempotent, additive).
# initdb runs deploy/sql only on an empty database, so an existing one needs these.
# Usage: scripts/migrate.sh k3s | lite
set -e
cd "$(dirname "$0")/.."
IN_PLACE="deploy/sql/009_service_desk.sql deploy/sql/010_approval_notes.sql deploy/sql/011_document_versions.sql deploy/sql/012_directory.sql deploy/sql/013_routing.sql deploy/sql/014_northwind.sql deploy/sql/016_channels.sql deploy/sql/017_request_policy.sql deploy/sql/018_kubernetes_workspace.sql deploy/sql/019_alerts.sql deploy/sql/020_lifecycle.sql deploy/sql/021_approval_steps.sql deploy/sql/022_governance.sql deploy/sql/023_approvals_ux.sql deploy/sql/025_alerts_ux.sql deploy/sql/026_people_ux.sql deploy/sql/027_eval_isolation.sql deploy/sql/028_more_real_resources.sql deploy/sql/029_grant_checks.sql deploy/sql/030_oncall_labels.sql"
case "${1:-}" in
  k3s)
    export KUBECONFIG="${KUBECONFIG:-$PWD/deploy/local/.kube/kubeconfig.yaml}"
    kubectl -n antara wait --for=condition=Ready pod/app-db-0 --timeout=180s >/dev/null
    run() { kubectl -n antara exec -i app-db-0 -- psql -q -v ON_ERROR_STOP=1 -U antara; }
    ;;
  lite)
    run() { docker compose -p antara-lite -f deploy/compose/docker-compose.yml -f deploy/compose/docker-compose.lite.yml \
      exec -T app-db psql -q -v ON_ERROR_STOP=1 -U antara; }
    ;;
  *)
    echo "usage: scripts/migrate.sh k3s|lite" >&2
    exit 2
    ;;
esac
for file in $IN_PLACE; do
  run < "$file"
done
echo "schema up to date ($(echo $IN_PLACE | wc -w | tr -d ' ') in-place migrations applied)"
