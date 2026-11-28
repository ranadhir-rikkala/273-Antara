#!/usr/bin/env sh
# Applies the schema files that are safe to run on a live database (idempotent, additive).
# initdb runs deploy/sql only on an empty database, so an existing one needs these.
# Usage: scripts/migrate.sh k3s | compose
set -e
cd "$(dirname "$0")/.."
IN_PLACE="deploy/sql/009_service_desk.sql deploy/sql/010_approval_notes.sql deploy/sql/011_accounts.sql"
case "${1:-}" in
  k3s)
    export KUBECONFIG="${KUBECONFIG:-$PWD/deploy/local/.kube/kubeconfig.yaml}"
    kubectl -n antara wait --for=condition=Ready pod/app-db-0 --timeout=180s >/dev/null
    run() { kubectl -n antara exec -i app-db-0 -- env PGOPTIONS=-cclient_min_messages=warning psql -q -v ON_ERROR_STOP=1 -U antara; }
    ;;
  compose)
    run() { docker compose -f deploy/compose/docker-compose.yml \
      exec -T -e PGOPTIONS=-cclient_min_messages=warning app-db psql -q -v ON_ERROR_STOP=1 -U antara; }
    ;;
  *)
    echo "usage: scripts/migrate.sh k3s|compose" >&2
    exit 2
    ;;
esac
for file in $IN_PLACE; do
  run < "$file"
done
echo "schema up to date ($(echo $IN_PLACE | wc -w | tr -d ' ') in-place migrations applied)"
