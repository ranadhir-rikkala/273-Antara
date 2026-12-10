#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
file="${1:-$root/deploy/gke/channels.env}"
export KUBECONFIG="${KUBECONFIG:-$root/deploy/gke/.kubeconfig}"
if [ ! -f "$file" ]; then
  cat <<USAGE
Put the channel settings in $file (git-ignored), one KEY=value per line, then rerun.
Fill in only the channels you have:
  SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
  TEAMS_WEBHOOK_URL=https://<workflow webhook url>
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587
  SMTP_USERNAME=you@gmail.com
  SMTP_PASSWORD=<16-character Google app password>
  SMTP_FROM=you@gmail.com
USAGE
  exit 1
fi
kubectl -n antara create secret generic antara-channels --from-env-file="$file" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n antara rollout restart deployment/notifier
kubectl -n antara rollout status deployment/notifier --timeout=180s
echo "Connected. Open Integrations and press Send test on each card."
