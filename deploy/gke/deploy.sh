#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
source "$STATE_FILE"
cd "$GKE_DIR/../.."
OVERLAY="$GKE_DIR/overlay"
TAG="${TAG:-$(git rev-parse --short HEAD)-$(date +%s)}"
MODELS="qwen2.5:7b nomic-embed-text"
CAPPED="qwen2.5:7b-antara=qwen2.5:7b=6 nomic-embed-text:antara=nomic-embed-text:latest=2"
APPS="api gateway agent tools ingest-cpu ingest-gpu reconciler notifier"

as_json() { kubectl create --dry-run=client -o json -f "$1"; }
tolerated() { python3 "$GKE_DIR/tolerate.py"; }
render() {
  kubectl kustomize --load-restrictor LoadRestrictionsNone "$OVERLAY" \
    | sed -e "s/ANTARA_HOST/$HOST/g" \
          -e "s#image: antara-app:dev#image: $REGISTRY/antara-app:$TAG#" \
          -e "s#imagePullPolicy: Never#imagePullPolicy: IfNotPresent#" \
          -e "s#docker.io/library/antara-signoz-udf:v0.0.1#$REGISTRY/antara-signoz-udf:v0.0.1#" \
          -e "s#storageClassName: local-path#storageClassName: standard-rwo#"
}
has_models() {
  local list
  list=$(kubectl -n antara exec "$1" -- ollama list 2>/dev/null) || return 1
  for model in $MODELS; do grep -q "^$model" <<<"$list" || return 1; done
}

echo "==> Building arm64 images and pushing them to Artifact Registry"
gcloud auth configure-docker "$GKE_REGION-docker.pkg.dev" --quiet >/dev/null 2>&1
docker build -q --platform linux/arm64 -t "$REGISTRY/antara-app:$TAG" . >/dev/null
docker build -q --platform linux/arm64 -t "$REGISTRY/antara-signoz-udf:v0.0.1" deploy/signoz/udf >/dev/null
docker push -q "$REGISTRY/antara-app:$TAG" >/dev/null
docker push -q "$REGISTRY/antara-signoz-udf:v0.0.1" >/dev/null

echo "==> Ingress: Traefik behind a regional load balancer on $PUBLIC_IP"
helm repo add traefik https://traefik.github.io/charts >/dev/null 2>&1 || true
helm repo update traefik >/dev/null
helm upgrade --install traefik traefik/traefik -n kube-system --version "$TRAEFIK_CHART" --wait --timeout 10m \
  -f "$GKE_DIR/traefik-values.yaml" --set "service.spec.loadBalancerIP=$PUBLIC_IP" >/dev/null

echo "==> KEDA"
as_json "https://github.com/kedacore/keda/releases/download/v${KEDA_VERSION}/keda-${KEDA_VERSION}.yaml" | tolerated \
  | kubectl apply --server-side --force-conflicts -f - >/dev/null
kubectl -n keda rollout status deploy/keda-operator --timeout=300s >/dev/null

echo "==> Applying the manifests"
kubectl apply --server-side --force-conflicts -f deploy/signoz/crds.yaml >/dev/null
kubectl wait --for=condition=Established --timeout=60s crd/clickhouseinstallations.clickhouse.altinity.com >/dev/null
kubectl -n antara delete job signoz-telemetrystore-migrator --ignore-not-found >/dev/null 2>&1 || true
render > "$GKE_DIR/.rendered.yaml"
as_json "$GKE_DIR/.rendered.yaml" | tolerated | kubectl apply -f - >/dev/null
api_ip=$(kubectl get endpoints kubernetes -o jsonpath='{.subsets[0].addresses[0].ip}')
kubectl -n antara patch networkpolicy allow-egress-to-kubernetes-api --type json \
  -p "[{\"op\":\"add\",\"path\":\"/spec/egress/0/to/-\",\"value\":{\"ipBlock\":{\"cidr\":\"$api_ip/32\"}}}]" >/dev/null

echo "==> Making sure both Ollama copies have the models"
until [ "$(kubectl -n antara get pods -l app=ollama --no-headers 2>/dev/null | grep -c Running)" -ge 2 ]; do sleep 5; done
missing=""
for pod in $(kubectl -n antara get pods -l app=ollama -o jsonpath='{.items[*].metadata.name}'); do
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
  KUBECONFIG="$KUBECONFIG" scripts/egress-window.sh open >/dev/null
  trap 'KUBECONFIG="$KUBECONFIG" scripts/egress-window.sh close >/dev/null' EXIT
  for pod in $missing; do
    for model in $MODELS; do pull "$pod" "$model" & done
  done
  wait
  KUBECONFIG="$KUBECONFIG" scripts/egress-window.sh close >/dev/null
  trap - EXIT
fi

echo "==> Thread-capped model tags (chat 6 threads, embeddings 2), checked against the pinned digests"
for pod in $(kubectl -n antara get pods -l app=ollama -o jsonpath='{.items[*].metadata.name}'); do
  for spec in $CAPPED; do
    IFS== read -r name base threads <<<"$spec"
    kubectl -n antara exec "$pod" -- ollama list | grep -q "^$name" && continue
    kubectl -n antara exec "$pod" -- sh -c "printf 'FROM $base\nPARAMETER num_thread $threads\n' > /tmp/$threads.mf && ollama create $name -f /tmp/$threads.mf" >/dev/null
  done
  kubectl -n antara exec "$pod" -- ollama list | grep antara
done

echo "==> Rolling out the app"
for name in $APPS; do kubectl -n antara rollout status "deploy/$name" --timeout=600s >/dev/null; done

echo "==> Waiting for https://$HOST"
for _ in $(seq 1 90); do
  curl -fs -o /dev/null "https://$HOST/healthz" && break
  sleep 5
done
curl -fs -o /dev/null "https://$HOST/healthz" || { echo "https://$HOST is not answering yet" >&2; exit 1; }

echo "==> Applying the in-place schema migrations"
KUBECONFIG="$KUBECONFIG" scripts/migrate.sh k3s

echo "==> Loading the demo documents"
ANTARA_URL="https://$HOST" scripts/seed.sh

echo "==> SigNoz dashboards"
kubectl -n antara port-forward pod/signoz-0 28080:8080 >/dev/null 2>&1 &
forward=$!
for _ in $(seq 1 30); do curl -fs -o /dev/null http://127.0.0.1:28080/signoz/api/v1/health && break; sleep 2; done
node_of() { kubectl -n antara get pod "$1" -o jsonpath='{.spec.nodeName}'; }
zone_of() { kubectl get node "$1" -o jsonpath='{.metadata.labels.topology\.kubernetes\.io/zone}'; }
node1=$(node_of app-db-0) node2=$(node_of app-db-standby-0)
python3 scripts/signoz_dashboards.py --signoz http://127.0.0.1:28080/signoz --kubernetes \
  --node "Node 1=$node1=$(zone_of "$node1"), primary databases" \
  --node "Node 2=$node2=$(zone_of "$node2"), standby databases"
alert_secret=$(kubectl -n antara get secret antara-alerts -o jsonpath='{.data.ALERT_WEBHOOK_SECRET}' 2>/dev/null | base64 -d || true)
if [ -n "$alert_secret" ]; then
  ALERT_WEBHOOK_SECRET="$alert_secret" python3 scripts/signoz_alerts.py --signoz http://127.0.0.1:28080/signoz
else
  echo "No antara-alerts Secret, so SigNoz alert rules were not set up (see scripts/signoz_alerts.py)"
fi
kill "$forward"

echo "==> Answering every suggested question in the background"
kubectl -n antara create job --from=cronjob/answer-keeper "answer-keeper-$(date +%s)" >/dev/null

echo "Antara on GKE is live at https://$HOST  (ops console: https://$HOST/#operations, SigNoz: https://$HOST/signoz)"
