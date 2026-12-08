# Deploying Antara on Google Kubernetes Engine

The cloud deployment. A regional GKE cluster in `us-central1` (project `antara-273-gke`) at `https://34-29-253-243.sslip.io`, with managed Kubernetes doing what k3s could not: a control plane replicated across three zones, node pools that add and remove machines on their own, persistent disks that follow a pod to a new node, and Dataplane V2 enforcing the network policies. The two-VM k3s standby was deleted on 2026-12-08.

| | |
| --- | --- |
| Control plane | Google-managed, 3 zones |
| App nodes | `default-pool`: `t2a-standard-4` (Arm) in zones a and b, autoscales to 4 |
| Model nodes | `models`: 2 × `c4a-standard-8` (Axion) in zones b and c, tainted `antara.dev/models` |
| Storage | `standard-rwo` persistent disks; Hyperdisk Balanced for the models |
| Ingress | Traefik in `kube-system` behind a regional load balancer, Let's Encrypt |

## Run it

```bash
deploy/gke/create-infra.sh      # registry, static IP, cluster, both node pools (about 15 min)
deploy/gke/deploy.sh            # images, Traefik, KEDA, manifests, models, demo documents
export KUBECONFIG=~/273-Antara/deploy/gke/.kubeconfig
```

`deploy.sh` pushes arm64 images to Artifact Registry, so run it again after every code change. GKE taints every Arm node with `kubernetes.io/arch=arm64:NoSchedule`; `tolerate.py` adds the toleration to every workload as it is applied.

## Cost and power

About $1.20 an hour with all four nodes running. Scale the node pools to zero between rehearsals; the cluster, its disks and the static IP stay:

```bash
deploy/gke/power.sh stop      # start | stop | status
deploy/gke/destroy.sh         # asks you to type 'delete'
```

GPUs are not available: the account's GPU quota is 0.
