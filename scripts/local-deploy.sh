#!/usr/bin/env sh
set -e
cd "$(dirname "$0")/.."
export KUBECONFIG="$PWD/deploy/local/.kube/kubeconfig.yaml"
docker build -q -t antara-app:dev . >/dev/null
docker build -q -t antara-signoz-udf:v0.0.1 deploy/signoz/udf >/dev/null
for node in antara-server antara-worker; do
  if docker inspect -f '{{.State.Running}}' "$node" 2>/dev/null | grep -q true; then
    docker save antara-app:dev antara-signoz-udf:v0.0.1 | docker exec -i "$node" ctr -n k8s.io images import - >/dev/null
  fi
done
docker image prune -f --filter label=project=antara >/dev/null
kubectl apply -f deploy/signoz/crds.yaml >/dev/null
kubectl -n antara delete job signoz-telemetrystore-migrator --ignore-not-found >/dev/null
kubectl wait --for=condition=Established --timeout=60s crd/clickhouseinstallations.clickhouse.altinity.com >/dev/null
if [ -f deploy/local/.worker-off ]; then
  kubectl kustomize --load-restrictor LoadRestrictionsNone deploy/local/overlay \
    | python3 -c '
import re, sys
docs = sys.stdin.read().split("\n---\n")
for i, doc in enumerate(docs):
    if re.search(r"^kind: StatefulSet$", doc, re.M) and re.search(r"^  name: ollama$", doc, re.M):
        docs[i] = re.sub(r"^  replicas: \d+$", "  replicas: 1\n  ordinals:\n    start: 1", doc, count=1, flags=re.M)
print("\n---\n".join(docs))
' | kubectl apply -f - >/dev/null
else
  kubectl kustomize --load-restrictor LoadRestrictionsNone deploy/local/overlay | kubectl apply -f - >/dev/null
fi
if [ -f deploy/local/.worker-off ]; then
  scripts/local-cluster.sh single-node
fi
if [ "$(kubectl get namespace instana-agent -o jsonpath='{.status.phase}' 2>/dev/null)" = "Active" ]; then
  kubectl apply -f deploy/instana/collector.yaml >/dev/null
fi
scripts/migrate.sh k3s
for name in api gateway agent tools ingest-cpu ingest-gpu reconciler notifier; do
  kubectl -n antara rollout restart "deploy/$name" >/dev/null
done
for name in api gateway agent tools ingest-cpu ingest-gpu reconciler notifier; do
  kubectl -n antara rollout status "deploy/$name" --timeout=180s >/dev/null
done
kubectl -n antara create job --from=cronjob/answer-keeper "answer-keeper-$(date +%s)" >/dev/null
echo "Antara redeployed on local k3s; suggested answers are being prepared in the background"
