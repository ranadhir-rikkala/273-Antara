#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
source "$STATE_FILE"
cd "$GCP_DIR/../.."
OVERLAY="$GCP_DIR/overlay"
MODELS="qwen2.5:7b nomic-embed-text"
CAPPED="qwen2.5:7b-antara=qwen2.5:7b=6 nomic-embed-text:antara=nomic-embed-text:latest=2"
APPS="api gateway agent tools ingest-cpu ingest-gpu reconciler notifier"

render() { kubectl kustomize --load-restrictor LoadRestrictionsNone "$OVERLAY" | sed "s/ANTARA_HOST/$HOST/g"; }
has_models() {
  local list
  list=$(kubectl -n antara exec "$1" -- ollama list 2>/dev/null) || return 1
  for model in $MODELS; do grep -q "^$model" <<<"$list" || return 1; done
}

echo "==> Building images for arm64 and loading them on both nodes"
docker build -q --platform linux/arm64 -t antara-app:dev . >/dev/null
docker build -q --platform linux/arm64 -t antara-signoz-udf:v0.0.1 deploy/signoz/udf >/dev/null
worker_ip=$(node_ip antara-worker 'accessConfigs[0].natIP')
for host in "$PUBLIC_IP" "$worker_ip"; do
  docker save antara-app:dev antara-signoz-udf:v0.0.1 | ssh_node "$host" sudo k3s ctr images import - >/dev/null
done

echo "==> Applying the manifests"
kubectl apply -f deploy/signoz/crds.yaml >/dev/null
kubectl wait --for=condition=Established --timeout=60s crd/clickhouseinstallations.clickhouse.altinity.com >/dev/null
kubectl -n antara delete job signoz-telemetrystore-migrator --ignore-not-found >/dev/null 2>&1 || true
render | kubectl apply -f - >/dev/null

echo "==> Making sure both Ollama copies have the models"
until [ "$(kubectl -n antara get pods -l 'app in (ollama,ollama-b)' --no-headers 2>/dev/null | grep -c Running)" -ge 3 ]; do sleep 5; done
missing=""
for pod in $(kubectl -n antara get pods -l 'app in (ollama,ollama-b)' -o jsonpath='{.items[*].metadata.name}'); do
  has_models "$pod" || missing="$missing $pod"
done
pull() {
  for _ in $(seq 1 10); do
    kubectl -n antara exec "$1" -- ollama pull "$2" >/dev/null 2>&1 && return 0
    sleep 10
  done
  kubectl -n antara exec "$1" -- ollama pull "$2" >/dev/null
}
if [ -n "$missing" ]; then
  kubectl -n kube-system rollout status deploy/coredns --timeout=300s >/dev/null
  KUBECONFIG="$KUBECONFIG" scripts/egress-window.sh open >/dev/null
  trap 'KUBECONFIG="$KUBECONFIG" scripts/egress-window.sh close >/dev/null' EXIT
  for pod in $missing; do
    for model in $MODELS; do pull "$pod" "$model"; done
  done
  KUBECONFIG="$KUBECONFIG" scripts/egress-window.sh close >/dev/null
  trap - EXIT
fi

echo "==> Building the thread-capped models (chat 6 threads, embeddings 2, so they never fight over 8 cores)"
for pod in $(kubectl -n antara get pods -l 'app in (ollama,ollama-b)' -o jsonpath='{.items[*].metadata.name}'); do
  for spec in $CAPPED; do
    IFS== read -r name base threads <<<"$spec"
    kubectl -n antara exec "$pod" -- sh -c "printf 'FROM $base\nPARAMETER num_thread $threads\n' > /tmp/$threads.mf && ollama create $name -f /tmp/$threads.mf" >/dev/null
  done
done

echo "==> Rolling out the app"
for name in $APPS; do kubectl -n antara rollout restart "deploy/$name" >/dev/null; done
for name in $APPS; do kubectl -n antara rollout status "deploy/$name" --timeout=600s >/dev/null; done

echo "==> Waiting for https://$HOST"
for _ in $(seq 1 60); do
  curl -fs -o /dev/null "https://$HOST/healthz" && break
  sleep 5
done
curl -fs -o /dev/null "https://$HOST/healthz" || { echo "https://$HOST is not answering yet" >&2; exit 1; }

echo "==> Loading the demo documents"
ANTARA_URL="https://$HOST" scripts/seed.sh

echo "==> Answering every suggested question in the background"
kubectl -n antara create job --from=cronjob/answer-keeper "answer-keeper-$(date +%s)" >/dev/null

echo "Antara is live at https://$HOST  (ops console: https://$HOST/ops, SigNoz: https://$HOST/signoz)"
