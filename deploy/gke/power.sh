#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"

pool_size() {
  gk container clusters resize "$GKE_CLUSTER" --region "$GKE_REGION" --node-pool "$1" --num-nodes "$2" >/dev/null
}
case "${1:-}" in
  start)
    gk container node-pools update default-pool --cluster "$GKE_CLUSTER" --region "$GKE_REGION" --enable-autoscaling --min-nodes 1 --max-nodes 2 >/dev/null
    gk container node-pools update models --cluster "$GKE_CLUSTER" --region "$GKE_REGION" --enable-autoscaling --min-nodes 1 --max-nodes 1 >/dev/null
    pool_size default-pool 1
    pool_size models 1
    echo "GKE nodes starting; the app is back in a few minutes"
    ;;
  stop)
    for pool in default-pool models; do
      gk container node-pools update "$pool" --cluster "$GKE_CLUSTER" --region "$GKE_REGION" --no-enable-autoscaling >/dev/null
      pool_size "$pool" 0
    done
    echo "GKE node pools scaled to 0 (the control plane and disks are still billed)"
    ;;
  status)
    gk container node-pools list --cluster "$GKE_CLUSTER" --region "$GKE_REGION"
    KUBECONFIG="$KUBECONFIG" kubectl get nodes -L antara.dev/pool,topology.kubernetes.io/zone 2>/dev/null || true
    ;;
  *) echo "usage: $0 start|stop|status" >&2; exit 1 ;;
esac
