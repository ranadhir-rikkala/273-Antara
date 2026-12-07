#!/usr/bin/env bash
export GCP_PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
export GCP_REGION="${GCP_REGION:-us-central1}"
export GCP_ZONE="${GCP_ZONE:-us-central1-a}"
export WORKER_ZONES="${WORKER_ZONES:-us-central1-a us-central1-b us-central1-c us-central1-f}"
export ANTARA_NAME="${ANTARA_NAME:-antara}"
export SUBNET_CIDR="${SUBNET_CIDR:-10.20.0.0/24}"
export NODE_TYPE="${NODE_TYPE:-t2a-standard-4}"
export WORKER_TYPE="${WORKER_TYPE:-c4a-standard-16}"
export DISK_GB="${DISK_GB:-60}"
export K3S_VERSION="${K3S_VERSION:-v1.31.4+k3s1}"
export KEDA_VERSION="${KEDA_VERSION:-2.17.2}"
GCP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export GCP_DIR
export STATE_FILE="${STATE_FILE:-$GCP_DIR/.state}"
export KEY_FILE="${KEY_FILE:-$GCP_DIR/antara-gcp.pem}"
export KUBECONFIG="$GCP_DIR/.kubeconfig"
[ -n "$GCP_PROJECT" ] || { echo "Set a project first: gcloud config set project <id>" >&2; exit 1; }
gc() { gcloud --project "$GCP_PROJECT" --quiet "$@"; }
ssh_node() { ssh -i "$KEY_FILE" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 "ubuntu@$1" "${@:2}"; }
disk_type() { case "$1" in c4a-*) echo hyperdisk-balanced ;; *) echo pd-balanced ;; esac; }
zone_of() { gc compute instances list --filter "name=$1" --format "value(zone.basename())"; }
node_ip() { gc compute instances describe "$1" --zone "$(zone_of "$1")" --format "value(networkInterfaces[0].$2)"; }
