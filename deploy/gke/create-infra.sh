#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"

gk services enable compute.googleapis.com container.googleapis.com artifactregistry.googleapis.com
gk artifacts repositories describe antara --location "$GKE_REGION" >/dev/null 2>&1 \
  || gk artifacts repositories create antara --repository-format docker --location "$GKE_REGION"
gk compute addresses describe antara-gke-ip --region "$GKE_REGION" >/dev/null 2>&1 \
  || gk compute addresses create antara-gke-ip --region "$GKE_REGION"
public_ip=$(gk compute addresses describe antara-gke-ip --region "$GKE_REGION" --format 'value(address)')

if ! gk container clusters describe "$GKE_CLUSTER" --region "$GKE_REGION" >/dev/null 2>&1; then
  gk container clusters create "$GKE_CLUSTER" --region "$GKE_REGION" --node-locations "$APP_ZONES" \
    --release-channel regular --enable-dataplane-v2 --enable-ip-alias \
    --machine-type "$APP_TYPE" --disk-type pd-balanced --disk-size 50 --num-nodes 1 \
    --enable-autoscaling --min-nodes 1 --max-nodes 2 --node-labels antara.dev/pool=apps \
    --logging SYSTEM --monitoring SYSTEM --labels project=antara
fi
if ! gk container node-pools describe models --cluster "$GKE_CLUSTER" --region "$GKE_REGION" >/dev/null 2>&1; then
  gk container node-pools create models --cluster "$GKE_CLUSTER" --region "$GKE_REGION" --node-locations "$MODEL_ZONES" \
    --machine-type "$MODEL_TYPE" --disk-type hyperdisk-balanced --disk-size 60 --num-nodes 1 \
    --enable-autoscaling --min-nodes 1 --max-nodes 1 --node-labels antara.dev/pool=models \
    --node-taints antara.dev/models=true:NoSchedule
fi
gk container clusters get-credentials "$GKE_CLUSTER" --region "$GKE_REGION"
chmod 600 "$KUBECONFIG"

cat > "$STATE_FILE" <<STATE
PUBLIC_IP=$public_ip
HOST=${public_ip//./-}.sslip.io
STATE
cat "$STATE_FILE"
kubectl get nodes -L antara.dev/pool,topology.kubernetes.io/zone
