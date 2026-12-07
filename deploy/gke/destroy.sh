#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
read -r -p "Delete GKE cluster $GKE_CLUSTER, its disks, registry and IP in $GKE_PROJECT? Type 'delete': " answer
[ "$answer" = delete ] || exit 1
gk container clusters delete "$GKE_CLUSTER" --region "$GKE_REGION"
gk compute addresses delete antara-gke-ip --region "$GKE_REGION"
gk artifacts repositories delete antara --location "$GKE_REGION"
rm -f "$STATE_FILE" "$KUBECONFIG" "$GKE_DIR/.rendered.yaml"
