#!/usr/bin/env sh
set -e
cd "$(dirname "$0")/.."
export KUBECONFIG="${KUBECONFIG:-$PWD/deploy/local/.kube/kubeconfig.yaml}"
command="${1:-}"
[ $# -gt 0 ] && shift
case "$command" in
  reset)
    kubectl -n antara exec deploy/temporal -- temporal --address temporal-frontend:7233 workflow terminate \
      --query 'ExecutionStatus="Running" AND (WorkflowType="AgentRunWorkflow" OR WorkflowType="AccessLeaseWorkflow")' \
      --reason "demo data reset" --yes > /dev/null
    kubectl -n antara exec -i app-db-0 -- psql -q -v ON_ERROR_STOP=1 -U antara < demo/reset.sql
    echo "ended open requests and leases; cleared tickets, approvals, access grants, incidents and the ops event log"
    ;;
  seed)
    python3 scripts/demo_data.py "$@"
    ;;
  fresh)
    "$0" reset
    "$0" seed "$@"
    ;;
  *)
    echo "usage: scripts/demo-data.sh reset|seed|fresh [--api URL]" >&2
    exit 2
    ;;
esac
