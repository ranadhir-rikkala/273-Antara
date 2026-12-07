#!/usr/bin/env bash
export GKE_PROJECT="${GKE_PROJECT:-antara-273-gke}"
export GKE_REGION="${GKE_REGION:-us-central1}"
export GKE_CLUSTER="${GKE_CLUSTER:-antara-gke}"
export APP_ZONES="${APP_ZONES:-us-central1-a,us-central1-b}"
export MODEL_ZONES="${MODEL_ZONES:-us-central1-b,us-central1-c}"
export APP_TYPE="${APP_TYPE:-t2a-standard-4}"
export MODEL_TYPE="${MODEL_TYPE:-c4a-standard-8}"
export KEDA_VERSION="${KEDA_VERSION:-2.17.2}"
export TRAEFIK_CHART="${TRAEFIK_CHART:-33.2.1}"
GKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export GKE_DIR
export STATE_FILE="${STATE_FILE:-$GKE_DIR/.state}"
export KUBECONFIG="$GKE_DIR/.kubeconfig"
export REGISTRY="$GKE_REGION-docker.pkg.dev/$GKE_PROJECT/antara"
export USE_GKE_GCLOUD_AUTH_PLUGIN=True
gk() { gcloud --project "$GKE_PROJECT" --quiet "$@"; }
