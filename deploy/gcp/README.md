# Deploying Antara on Google Cloud

The same two-node layout as [deploy/aws](../aws/README.md), on two ARM VMs in `us-central1`: the server is a `t2a-standard-4` (4 vCPUs, 16 GB) and the worker, which runs the model that answers questions, a `c4a-standard-16` (16 Axion vCPUs, 64 GB) on a Hyperdisk boot disk. The worker runs two copies of `qwen2.5:7b` (`ollama-0` and `ollama-b`), each with 6 threads for chat and 2 for embeddings; the gateway sends each call to the less busy copy and falls back to `ollama-1` on the server. The worker goes in the first zone with C4A capacity; on Nov 27 that was `us-central1-b`. `antara-server` holds the control plane and the database primaries; `antara-worker` is tainted `antara.dev/workers-only`. The app is public at `https://<static-ip>.sslip.io` with a Let's Encrypt certificate and no login: as on the laptop, the role picker chooses who you are, so anyone with the link can use the ops console, SigNoz and the Temporal UI. The images built on Apple Silicon run as they are.

## Cost

About $0.95 an hour for both nodes while running, plus about $12 a month for the disks and the static IP while stopped. A new question takes 10-60 s on `qwen2.5:7b`, and two can run at once without slowing each other; on the server's standby copy it takes minutes; a suggested or repeated one comes from the answer cache in under a second.

## Before you start

```bash
brew install --cask google-cloud-sdk
gcloud auth login
gcloud config set project <project-id>
```

The project needs billing (or the free trial) linked, and a **T2A CPUs** quota of at least 8 in `us-central1` (IAM & Admin → Quotas).

## Run it

```bash
deploy/gcp/create-infra.sh
deploy/gcp/bootstrap.sh
deploy/gcp/deploy.sh
export KUBECONFIG=~/273-Antara/deploy/gcp/.kubeconfig
```

`create-infra.sh` makes the network `antara` (10.20.0.0/24, clear of the k3s pod and service ranges), firewall rules (SSH and the Kubernetes API from your IP only, 80 and 443 from anywhere), an SSH key in `deploy/gcp/antara-gcp.pem`, a static IP and the two VMs. Run `deploy.sh` again after every code change.

## Replace the worker

```bash
kubectl drain antara-worker --ignore-daemonsets --delete-emptydir-data --force
gcloud compute instances delete antara-worker --zone <its zone>
kubectl delete node antara-worker
deploy/gcp/create-infra.sh worker   # WORKER_TYPE=... to choose another machine
deploy/gcp/bootstrap.sh worker      # joins it and recreates its volume folders
deploy/gcp/deploy.sh                # images, model download, rollout
```

The database standbys copy themselves from their primaries again and the object-store replica re-syncs.

## Lock egress, save credits, tear down

```bash
deploy/gcp/egress.sh lock      # nodes reach only 10.20.0.0/24; unlock before redeploying
deploy/gcp/power.sh stop       # start | stop | status
deploy/gcp/destroy.sh          # asks you to type 'delete'
```
