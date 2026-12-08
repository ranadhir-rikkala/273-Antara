#!/usr/bin/env sh
# Antara on Kubernetes (k3s in Docker), sized for a 16 GB laptop: one node, one pod per service,
# memory limits everywhere, the thread-capped 1.5B model and a trimmed SigNoz with pod and container metrics.
# Usage: scripts/k8s-lite.sh up | redeploy | seed | demo | status | down
# The compose lite stack (scripts/lite.sh) is stopped first; the two do not fit in memory together.
set -e
cd "$(dirname "$0")/.."
ROOT="$PWD"
export KUBECONFIG="$ROOT/deploy/local/.kube/kubeconfig.yaml"
URL="http://localhost:8000"
SIGNOZ="$URL/signoz"
KEDA="https://github.com/kedacore/keda/releases/download/v2.17.2/keda-2.17.2.yaml"
K="kubectl -n antara"
CHAT_BASE="qwen2.5:1.5b"
CHAT_MODEL="qwen2.5-lite"
EMBED_MODEL="nomic-embed-text"

step() { printf '\n== %s\n' "$1"; }

wait_for() {
  printf 'waiting for %s' "$1"
  for _ in $(seq 1 "${3:-150}"); do
    curl -fs "$2" > /dev/null 2>&1 && { echo; return 0; }
    printf '.'
    sleep 2
  done
  echo " not up yet" >&2
  return 1
}

apply_overlay() {
  kubectl apply -f deploy/signoz/crds.yaml > /dev/null
  kubectl wait --for=condition=Established --timeout=60s crd/clickhouseinstallations.clickhouse.altinity.com > /dev/null
  kubectl kustomize --load-restrictor LoadRestrictionsNone deploy/local-lite | kubectl apply -f - > /dev/null
}

start_node() {
  docker run --rm --privileged busybox:1.36.1 sysctl -w fs.inotify.max_user_instances=1024 fs.inotify.max_user_watches=524288 > /dev/null
  (cd deploy/local && docker compose up -d k3s > /dev/null 2>&1)
  until docker exec antara-server test -s /var/lib/rancher/k3s/server/token 2>/dev/null; do sleep 2; done
  printf 'K3S_TOKEN=%s\n' "$(docker exec antara-server cat /var/lib/rancher/k3s/server/token)" > deploy/local/.env
  docker exec antara-server mount --make-rshared /
  docker exec antara-server sh -c '[ -f /etc/machine-id ] || { rmdir /etc/machine-id 2>/dev/null; cat /proc/sys/kernel/random/uuid | tr -d - > /etc/machine-id; }'
  touch deploy/local/.worker-off
  until kubectl get nodes --no-headers 2>/dev/null | grep -q ' Ready'; do sleep 3; done
}

# Ollama gets the models from the compose stack's volume when it has them; otherwise it downloads them
# through a short egress window. Then it builds the thread-capped chat model and pins its digest.
load_models() {
  $K wait --for=jsonpath='{.status.phase}'=Running pod/ollama-0 --timeout=600s > /dev/null
  if ! $K exec ollama-0 -- ollama list 2>/dev/null | grep -q "^$CHAT_BASE"; then
    if docker volume inspect antara-ollama > /dev/null 2>&1; then
      echo "copying models from the compose stack"
      docker run --rm -v antara-ollama:/m busybox:1.36.1 tar -C /m -cf - models | $K exec -i ollama-0 -- tar -C /root/.ollama -xf -
    else
      echo "downloading models (egress opens for the download only)"
      $K delete networkpolicy default-deny allow-egress-inside-cluster --ignore-not-found > /dev/null
      $K exec ollama-0 -- ollama pull "$CHAT_BASE"
      $K exec ollama-0 -- ollama pull "$EMBED_MODEL"
      apply_overlay
    fi
  fi
  $K exec ollama-0 -- sh -c "printf 'FROM $CHAT_BASE\nPARAMETER num_thread 6\n' > /tmp/Modelfile && ollama create $CHAT_MODEL -f /tmp/Modelfile" > /dev/null
  pin_models
}

# The gateway serves only models whose digests match PINNED_MODEL_DIGESTS. Pins come from the model
# server itself, so they must be written again after every apply, which resets the config map.
pin_models() {
  $K rollout status deploy/api --timeout=300s > /dev/null
  $K rollout status statefulset/ollama --timeout=600s > /dev/null
  $K wait --for=condition=Ready pod/ollama-0 --timeout=300s > /dev/null
  pins=$($K exec deploy/api -- python -c '
import json, httpx
models = {m["name"]: m["digest"] for m in httpx.get("http://ollama:11434/api/tags", timeout=10).json()["models"]}
wanted = ["qwen2.5-lite:latest", "qwen2.5:1.5b", "nomic-embed-text:latest"]
print(json.dumps({name: models[name] for name in wanted if name in models}))')
  $K patch configmap antara-config --type merge -p "{\"data\":{\"PINNED_MODEL_DIGESTS\":$(printf '%s' "$pins" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')}}" > /dev/null
  echo "models pinned: $pins"
  $K rollout restart deploy/gateway > /dev/null
  $K rollout status deploy/gateway --timeout=180s > /dev/null
}

case "${1:-}" in
  pin)
    pin_models
    ;;
  up)
    step "Stopping the compose lite stack (its data is kept)"
    docker compose -p antara-lite -f deploy/compose/docker-compose.yml -f deploy/compose/docker-compose.lite.yml \
      -f deploy/compose/docker-compose.signoz.yml stop > /dev/null 2>&1 || true

    step "Building the web app"
    (cd web && { [ -d node_modules ] || npm ci --no-audit --no-fund; } && npm run build > /dev/null)

    step "Starting k3s (one node)"
    start_node
    kubectl get crd scaledobjects.keda.sh > /dev/null 2>&1 || kubectl apply --server-side -f "$KEDA" > /dev/null
    kubectl -n keda rollout status deploy/keda-operator --timeout=300s > /dev/null

    step "Building images and loading them into the node"
    docker build -q -t antara-app:dev . > /dev/null
    docker build -q -t antara-signoz-udf:v0.0.1 deploy/signoz/udf > /dev/null
    docker save antara-app:dev antara-signoz-udf:v0.0.1 | docker exec -i antara-server ctr -n k8s.io images import - > /dev/null

    step "Deploying"
    $K delete job signoz-telemetrystore-migrator --ignore-not-found > /dev/null 2>&1 || true
    apply_overlay
    load_models

    step "Database migrations"
    scripts/migrate.sh k3s

    step "Restarting the app on the new image and pinned models"
    for name in api gateway agent tools ingest-cpu ingest-gpu reconciler notifier; do $K rollout restart "deploy/$name" > /dev/null; done
    for name in api gateway agent tools ingest-cpu ingest-gpu reconciler notifier; do $K rollout status "deploy/$name" --timeout=300s > /dev/null; done
    wait_for "the API" "$URL/healthz"

    step "SigNoz dashboards"
    if wait_for "SigNoz" "$SIGNOZ/api/v1/health" 300; then
      python3 scripts/signoz_dashboards.py --signoz "$SIGNOZ" --kubernetes
    fi

    echo
    echo "helpdesk    $URL"
    echo "dashboards  $URL/ops   (SigNoz: admin@antara.local / Antara-Observe-2026!)"
    echo "temporal    $URL/temporal"
    echo "next: scripts/k8s-lite.sh seed"
    ;;
  redeploy)
    # After a code change: rebuild the web app and image, load it into the node, restart the app pods.
    (cd web && npm run build > /dev/null)
    docker build -q -t antara-app:dev . > /dev/null
    docker save antara-app:dev | docker exec -i antara-server ctr -n k8s.io images import - > /dev/null
    apply_overlay
    pin_models
    scripts/migrate.sh k3s > /dev/null
    for name in api gateway agent tools ingest-cpu ingest-gpu reconciler notifier; do $K rollout restart "deploy/$name" > /dev/null; done
    for name in api gateway agent tools ingest-cpu ingest-gpu reconciler notifier; do $K rollout status "deploy/$name" --timeout=300s > /dev/null; done
    python3 scripts/signoz_dashboards.py --signoz "$SIGNOZ" --kubernetes
    echo "redeployed"
    ;;
  seed)
    ANTARA_URL="$URL" scripts/seed.sh
    ;;
  demo)
    $K exec deploy/temporal -- temporal workflow terminate \
      --query 'ExecutionStatus="Running" AND (WorkflowType="AgentRunWorkflow" OR WorkflowType="AccessLeaseWorkflow")' \
      --reason "demo data reset" --yes > /dev/null 2>&1 || true
    $K exec -i app-db-0 -- psql -q -v ON_ERROR_STOP=1 -U antara < demo/reset.sql
    python3 scripts/demo_data.py --api "$URL" "$@"
    ;;
  status)
    kubectl get nodes
    $K get pods
    docker stats --no-stream antara-server
    ;;
  down)
    (cd deploy/local && docker compose stop)
    echo "k3s stopped; scripts/k8s-lite.sh up starts it again, or scripts/lite.sh up for the compose stack"
    ;;
  *)
    echo "usage: scripts/k8s-lite.sh up|redeploy|seed|demo|status|down" >&2
    exit 2
    ;;
esac
