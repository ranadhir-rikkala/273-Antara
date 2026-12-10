#!/usr/bin/env bash
# Adds two IAM bindings straight on real resources, outside Antara, so the governance agent's drift check has
# something to find: Quinn (a Sales contractor) reading the finance reports bucket and Paul (Sales) subscribing
# to the payments topic. Neither ever had an Antara grant there. Idempotent.
# Usage: scripts/plant-drift.sh up|down|status
set -euo pipefail
PROJECT="${PROJECT:-antara-273-gke}"
BUCKET="gs://$PROJECT-finance-reports"
TOPIC="payments-events"
QUINN="serviceAccount:persona-quinn@$PROJECT.iam.gserviceaccount.com"
PAUL="serviceAccount:persona-paul@$PROJECT.iam.gserviceaccount.com"
READER="roles/storage.objectViewer"
SUBSCRIBER="roles/pubsub.subscriber"

up() {
  gcloud storage buckets add-iam-policy-binding "$BUCKET" --member "$QUINN" --role "$READER" --quiet >/dev/null
  gcloud pubsub topics add-iam-policy-binding "$TOPIC" --project "$PROJECT" --member "$PAUL" --role "$SUBSCRIBER" \
    --quiet >/dev/null
  echo "planted: $QUINN $READER on $BUCKET; $PAUL $SUBSCRIBER on $TOPIC"
  echo "run a governance scan (Governance page, or POST /governance/scan as a security lead) to flag them"
}

down() {
  gcloud storage buckets remove-iam-policy-binding "$BUCKET" --member "$QUINN" --role "$READER" \
    --quiet >/dev/null 2>&1 || true
  gcloud pubsub topics remove-iam-policy-binding "$TOPIC" --project "$PROJECT" --member "$PAUL" --role "$SUBSCRIBER" \
    --quiet >/dev/null 2>&1 || true
  echo "removed both planted bindings"
}

status() {
  gcloud storage buckets get-iam-policy "$BUCKET" --format json |
    python3 -c "import json,sys; print('bucket:', any('$QUINN' in b.get('members', []) and b['role'] == '$READER'
      for b in json.load(sys.stdin).get('bindings', [])))"
  gcloud pubsub topics get-iam-policy "$TOPIC" --project "$PROJECT" --format json |
    python3 -c "import json,sys; print('topic:', any('$PAUL' in b.get('members', []) and b['role'] == '$SUBSCRIBER'
      for b in json.load(sys.stdin).get('bindings', [])))"
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  status) status ;;
  *) echo "usage: scripts/plant-drift.sh up|down|status" >&2; exit 2 ;;
esac
