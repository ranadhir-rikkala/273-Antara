#!/usr/bin/env sh
# Scaled-down local stack for a laptop: the app, the 1.5B model in an Ollama container, and SigNoz.
# Usage: scripts/lite.sh up | seed | demo | down | reset | status | logs [service]
# NO_SIGNOZ=1 scripts/lite.sh up leaves SigNoz out (about 2.5 GB less memory; no traces or ops dashboards).
set -e
cd "$(dirname "$0")/.."
FILES="-f deploy/compose/docker-compose.yml -f deploy/compose/docker-compose.lite.yml"
[ -z "${NO_SIGNOZ:-}" ] && FILES="$FILES -f deploy/compose/docker-compose.signoz.yml"
COMPOSE="docker compose -p antara-lite $FILES"
URL="http://localhost:8010"
SIGNOZ="http://localhost:8301/signoz"
command="${1:-}"
[ $# -gt 0 ] && shift

wait_for() {
  printf 'waiting for %s' "$1"
  for _ in $(seq 1 "${3:-90}"); do
    curl -fs "$2" > /dev/null 2>&1 && { echo; return 0; }
    printf '.'
    sleep 2
  done
  echo " not up yet; check: scripts/lite.sh logs" >&2
  return 1
}

case "$command" in
  up)
    command -v npm > /dev/null || { echo "install Node.js first (brew install node)" >&2; exit 1; }
    (cd web && { [ -d node_modules ] || npm ci --no-audit --no-fund; } && npm run build)
    $COMPOSE "$@" up -d --build
    $COMPOSE logs --no-log-prefix ollama-init 2>/dev/null | tail -1
    scripts/migrate.sh lite
    wait_for "the API" "$URL/healthz"
    if [ -z "${NO_SIGNOZ:-}" ]; then
      wait_for "SigNoz" "$SIGNOZ/api/v1/health" 120 && python3 scripts/signoz_dashboards.py --signoz "$SIGNOZ"
    fi
    echo "helpdesk  $URL"
    [ -z "${NO_SIGNOZ:-}" ] && echo "ops       $URL/ops  (SigNoz dashboards; admin@antara.local / Antara-Observe-2026!)"
    echo "actions   $URL/#operations  (sign in as erin · SRE)"
    echo "temporal  http://localhost:8243"
    echo "next: scripts/lite.sh seed"
    ;;
  seed)
    ANTARA_URL="$URL" scripts/seed.sh
    ;;
  demo)
    $COMPOSE exec -T temporal temporal workflow terminate \
      --query 'ExecutionStatus="Running" AND (WorkflowType="AgentRunWorkflow" OR WorkflowType="AccessLeaseWorkflow")' \
      --reason "demo data reset" --yes > /dev/null 2>&1 || true
    $COMPOSE exec -T app-db psql -q -v ON_ERROR_STOP=1 -U antara < demo/reset.sql
    echo "ended open requests and leases; cleared tickets, approvals, access grants, incidents and the ops event log"
    python3 scripts/demo_data.py --api "$URL" "$@"
    ;;
  down)
    $COMPOSE --profile full --profile auth down "$@"
    ;;
  reset)
    $COMPOSE --profile full --profile auth down -v
    ;;
  status)
    $COMPOSE ps
    docker stats --no-stream $($COMPOSE ps -q)
    ;;
  logs)
    $COMPOSE logs -f --tail 100 "$@"
    ;;
  *)
    echo "usage: scripts/lite.sh up|seed|demo|down|reset|status|logs [service]" >&2
    exit 2
    ;;
esac
