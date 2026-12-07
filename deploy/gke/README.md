# Deploying Antara on Google Kubernetes Engine

The primary cloud deployment. A regional GKE cluster in `us-central1` (project `antara-273-gke`) runs the same manifests as the VMs, with managed Kubernetes doing what k3s could not: a control plane replicated across three zones, node pools that add and remove machines on their own, persistent disks that follow a pod to a new node, and Dataplane V2 enforcing the network policies. The two-VM k3s deployment in [deploy/gcp](../gcp/README.md) (project `antara-273-demo`) stays running as a warm standby with its own data.

| | GKE (primary) | VMs (standby) |
| --- | --- | --- |
| URL | `https://34-29-253-243.sslip.io` | `https://136-65-188-241.sslip.io` |
| Control plane | Google-managed, 3 zones | k3s on `antara-server` |
| App nodes | `default-pool`: 2 × `t2a-standard-4` (Arm) in zones a and b, autoscales to 4 | `antara-server` `t2a-standard-4` |
| Model nodes | `models`: 2 × `c4a-standard-8` (Axion) in zones b and c, tainted `antara.dev/models` | `antara-worker` `c4a-standard-16` |
| Storage | `standard-rwo` persistent disks; Hyperdisk Balanced for the models | local-path on each node |
| Ingress | Traefik in `kube-system` behind a regional load balancer, Let's Encrypt | k3s Traefik, Let's Encrypt |

The two deployments sit in separate projects because each Google Cloud project is capped at 32 vCPUs and the VMs use 20.

## Switch between them

Every page shows a **Serving from GKE | VM** switch at the top of the sidebar. Its dot shows whether the other deployment answers `/healthz` (checked every 10 s). Clicking the other side opens it as the same demo person, on the same page. If GKE does not load at all, open the VM URL directly.

The switch reads `DEPLOYMENT_NAME`, `PEER_NAME` and `PEER_URL` from each overlay's config.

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
