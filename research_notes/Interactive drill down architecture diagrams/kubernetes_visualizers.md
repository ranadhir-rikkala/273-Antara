# Live Kubernetes and service-map visualizers for a local, offline class demo

Context: k3s on a Mac (Colima/Docker), two nodes, no cluster egress, no external data. Repo status numbers below were pulled from the GitHub API on 2026-11-17 (`gh api repos/<owner>/<repo>` and `/releases/latest`). The GitHub repo URL is the source for each status line.

## Which cluster visualizers are current and maintained (2025-2026), and how do they compare?

### Takeaway
Headlamp is the clear default. It is the official successor to the archived Kubernetes Dashboard, actively released (v0.46.0, Oct 2026), Apache-2.0, needs no account, and its telemetry is off by default. It has a clickable Map view plus normal list → detail → pod → container drill-down. Freelens (desktop) and k9s (terminal) are good maintained companions. KubeView v2 and Radar give the most graph-like topology. Kubernetes Dashboard, Octant, kube-ops-view, Weave Scope, Skooner and OpenLens are archived or dead. Kiali needs Istio. Lens needs a login.

### Status table (verified via GitHub API, 2026-11-17)

| Tool | Archived? | Last push | Latest release | License | Stars |
| --- | --- | --- | --- | --- | --- |
| Headlamp (kubernetes-sigs) | No | 2026-11-18 | v0.46.0 (2026-10-15) | Apache-2.0 | 7.6k |
| Kubernetes Dashboard | **Yes, 2026-01-21** | 2026-01-21 | chart 7.14.0 (2025-10-30) | Apache-2.0 | 15.4k |
| Freelens | No | 2026-11-18 | v2.0.0 (2026-10-28) | MIT | 5.8k |
| OpenLens (MuhammedKalkan) | No, but dead | 2024-05-03 | v6.5.2-366 (2023-06-30) | none listed | 4.5k |
| Lens (lensapp/lens public repo) | No | 2025-02-11 | 2024-01-31 | MIT (repo); product is commercial | 23k |
| k9s | No | 2026-11-16 | v0.51.0 (2026-06-06) | Apache-2.0 | 35k |
| KubeView v2 (benc-uk) | No | 2026-10-29 | 2.2.1 (2026-09-14) | MIT | 1.2k |
| Radar (skyhook-io) | No | 2026-11-18 | v1.20.3 (2026-11-13) | Apache-2.0 | 4.1k |
| kube-ops-view (hjacobs) | **Yes** | 2020-10-02 | 20.4.0 (2020-04-26) | GPL-3.0 | 1.8k |
| Octant (vmware-archive) | **Yes** | 2023-01-19 | v0.25.1 (2022-02-24) | Apache-2.0 | 6.2k |
| Kubevious | No | 2026-06-13 | v1.1 (2022-10-12) | Apache-2.0 | 1.8k |
| Skooner | No (not flagged) but inactive | last commit 2024-06-30 | no GitHub releases | Apache-2.0 | 1.4k |
| Weave Scope | Not flagged archived, but abandoned | 2023-07-07 | v1.13.2 (2021-04-09) | Apache-2.0 | 5.9k |
| Kiali | No | 2026-11-17 | v2.35.0 (2026-11-15) | Apache-2.0 | 3.6k |

### Cited Findings

**Kubernetes Dashboard (archived)**
- The repo "was archived by the owner on Jan 21, 2026. It is now read-only". The README says: "This project is now archived and no longer maintained due to lack of active maintainers and contributors. Please consider using **Headlamp** instead", and notes Headlamp moved under SIG UI. — [kubernetes/dashboard](https://github.com/kubernetes/dashboard)
- The Kubernetes project blog covers the transition — [From Kubernetes Dashboard to Headlamp (kubernetes.io, 2026-06-01)](https://kubernetes.io/blog/2026/06/01/dashboard-to-headlamp/). Headlamp also published a migration guide on 2026-05-15 — [Headlamp blog](https://headlamp.dev/blog/)

**Headlamp**
- Described as "an easy-to-use and extensible Kubernetes web UI". It runs in-cluster (opened in a browser) or as a desktop app that uses your kubeconfig. — [Headlamp docs](https://headlamp.dev/docs/latest/)
- In-cluster install: `helm repo add headlamp https://kubernetes-sigs.github.io/headlamp/`, then `helm install my-headlamp headlamp/headlamp --namespace kube-system`, then `kubectl port-forward -n kube-system service/headlamp 8080:80`. Login uses a service account token or OIDC. — [Headlamp in-cluster install](https://headlamp.dev/docs/latest/installation/in-cluster/)
- External fetches the in-cluster docs mention: chart from kubernetes-sigs.github.io, images from ghcr.io and registry.k8s.io, and plugin sources from Artifact Hub through a plugin-manager sidecar. The page does not cover offline plugin install. — [Headlamp in-cluster install](https://headlamp.dev/docs/latest/installation/in-cluster/)
- Telemetry: "Telemetry is **backend-only** today. Both tracing and metrics are **disabled by default**." It is OpenTelemetry tracing/metrics for operators, not phone-home analytics. — [headlamp docs/development/telemetry.md](https://github.com/kubernetes-sigs/headlamp/blob/main/docs/development/telemetry.md)
- Map view: added in v0.26 as beta. It draws the cluster as an interactive graph: each node is a resource, edges show relationships (for example ReplicaSet → its Pods). Clicking a node opens details in a side panel, hovering shows a preview, and you can search and filter. It is meant for troubleshooting ("if a pod fails, find which services or deployments depend on it"). — [Making sense of Kubernetes with Headlamp's Map view (Jan 2025)](https://headlamp.netlify.app/blog/2025/01/17/making-sense-of-kubernetes-with-headlamps-map-view)
- Later releases added Custom Resources and Gateway API objects to the map, plus "Projects" (an application-grouped view, Nov 2025). — [Headlamp in 2025: Project Highlights (kubernetes.io, 2026-01-22)](https://www.kubernetes.io/blog/2026/01/22/headlamp-in-2025-project-highlights/); [Headlamp Projects (Nov 2025)](https://kinvolk.io/blog/2025/11/view-and-manage-kubernetes-applications-with-headlamp-projects)
- Plugins can extend the map with their own resource sources. — [Extending the map](https://headlamp.netlify.app/docs/latest/development/plugins/functionality/extending-the-map)
- Active 2026 development includes an AI Assistant, HolmesGPT and MCP integrations, and Argo CD and Kueue plugins. — [Headlamp blog](https://headlamp.dev/blog/)

**Freelens / OpenLens / Lens**
- Freelens is a "Free IDE for Kubernetes", a fork of Open Lens (the core of Lens Desktop). MIT license. macOS 13 or later. Install with `brew install --cask freelens`. Extension system with many Open Lens extensions ported. The README does not say whether it collects telemetry or needs an account. — [freelensapp/freelens](https://github.com/freelensapp/freelens)
- OpenLens builds stopped: last release 2023-06-30, last push 2024-05 (GitHub API). — [MuhammedKalkan/OpenLens](https://github.com/MuhammedKalkan/OpenLens)
- Lens Desktop needs activation with a Lens ID at first launch. Online activation is the default; offline activation is a paid feature. The free Personal tier covers personal use, education and small startups. — [Activate Lens Desktop](https://docs.k8slens.dev/getting-started/activate-lens-desktop); [Lens ID](https://docs.k8slens.dev/lens-id). Forum users report activation and login errors — [Lens forum](https://forums.k8slens.dev/t/lens-desktop-login-error-please-try-again-later/3157)

**k9s**
- Terminal UI. `:xray RESOURCE [NAMESPACE]` draws a tree for po, svc, dp, rs, sts or ds, and `:pulses` (`:pu`) shows a live activity dashboard. Keys `d`/`v`/`e`/`l` describe, view, edit and show logs. — [k9s commands](https://k9scli.io/topics/commands/)

**KubeView v2**
- A ground-up rewrite (Go backend, static HTML/JS frontend using G6, Alpine.js and Bulma). It draws resources (Pods, Deployments, Services, ConfigMaps, Secrets, Ingresses, and more) as a graph of derived relationships, colors them red, green or grey by health, and opens a side panel with properties, labels and annotations. It also shows namespace events live over SSE and pod logs (can be disabled with `DISABLE_POD_LOGS`). Read-only: it needs only get/list/watch and has no auth of its own (RBAC only). Install via the Helm chart in `deploy/helm`, a binary, or `docker run` with kubeconfig mounted on port 8000. — [benc-uk/kubeview](https://github.com/benc-uk/kubeview)

**Radar (Skyhook), a newer 2026 option**
- "The missing open-source Kubernetes UI…": Issues, Topology, event timeline, Helm, GitOps, live service traffic and audits in one Go binary. Runs as a `kubectl` plugin (`brew install kubectl-radar`), as a desktop app, or in-cluster with Helm. The Traffic view visualizes "live network traffic between services using Hubble, Caretta, Istio, or Beyla". It has a built-in MCP server, which is on by default and includes write tools; `--no-mcp` turns it off. — [skyhook-io/radar README](https://github.com/skyhook-io/radar)
- Local use: `kubectl radar` opens a UI at http://localhost:9280 using the current kubeconfig. It has a topology view, timeline and per-pod resource views. — [William Lam, Feb 2026](https://williamlam.com/2026/02/modern-kubernetes-visualization-using-radar.html)

**Kubevious**
- An app-centric "assurance, validation, and introspection" suite: a CLI plus a Dashboard with "a labeled, relational view of everything running in your Kubernetes cluster". Docker image kubevious/kubevious. Governance "yet to be defined". — [kubevious/kubevious](https://github.com/kubevious/kubevious). Last release v1.1 was in Oct 2022 (GitHub API).

**Weave Scope**
- Weaveworks shut down in February 2024. — [SiliconANGLE](https://siliconangle.com/2024/02/05/kubernetes-automation-startup-weaveworks-shuts); [The Register](https://www.theregister.com/2024/02/06/weaveworks_folds/). A third-party comparison says Scope is no longer maintained — [Better Stack, 2026](https://betterstack.com/community/comparisons/weave-scope-alternatives/). Last release April 2021 (GitHub API).

**Kiali**
- Kiali works only with an Istio service mesh ("Kiali can only be used with Istio service mesh"). — [Red Hat developers](https://developers.redhat.com/topics/service-mesh/); [Kiali docs](https://kiali.io/docs/_print/). It is actively released (v2.35.0, 2026-11-15) but out of scope unless Istio is added.

### Inferences
- **Best fit for this project: Headlamp in-cluster via Helm.** It is maintained, CNCF/SIG-UI, needs no account, and has telemetry off by default. The cluster has no egress, so mirror or pre-load the images (ghcr.io and registry.k8s.io) as the project already does for other images, and skip the plugin-manager sidecar. The desktop build (`brew install --cask headlamp`) works with the existing kubeconfig and needs nothing in-cluster, which is the simplest option.
- Port clash: Headlamp's documented port-forward uses 8080, which Jenkins holds on this Mac. Forward to another port (for example 4466:80).
- Beginner-friendliness ranking (inference): Headlamp Map view and KubeView (graph, colors, click for details) > Radar (rich but busy) > Freelens (IDE-like lists) > k9s (terminal, great for operators, hard for beginners).
- KubeView is the simplest graph and is read-only, so it is safe to show to an audience. The Helm chart runs in-cluster with no auth (RBAC only), so keep it port-forwarded, not exposed.
- Radar's traffic view needs Hubble, Caretta, Istio or Beyla; k3s with flannel has none of these by default. Its default-on MCP write tools should be turned off (`--no-mcp`) for a demo.
- Kubevious: it has had no release since 2022, so treat it as stale even though the repo is not archived.

### Gaps
- No primary source confirming whether Freelens sends telemetry or needs an account (its README is silent). Inspect the app settings before the demo.
- Did not confirm whether a maintained kube-ops-view fork exists (the GitHub repo is archived; the author may have moved it elsewhere). Unverified.
- Did not verify whether Headlamp's Map view groups by node (node → pod placement). The cited sources describe ownership and service edges only.
- Did not fully verify Radar's telemetry/analytics behavior (grep of its README found no telemetry mention).
- Komodor and groundcover were not researched in depth. Both are commercial platforms with a vendor-hosted UI or backend, so they fail the "no data sent to external services" constraint. No sources were fetched, so treat this as unverified.

## SigNoz and other self-hosted service maps built from traces

### Takeaway
SigNoz (already self-hosted in this project at `/signoz`) has a built-in **Service Map** in the left navigation, built from traces, showing nodes (services, DBs, messaging) and edges with P99 latency, RPS and error rate. It has **no drill-down**: clicking nodes or edges does nothing. Use Services/Application Details or Trace Explorer to go deeper. Jaeger has a Dependencies (DAG) view, but the project removed Jaeger.

### Cited Findings
- SigNoz Service Map is built from traces. Calls between each pair of endpoints are aggregated into one edge over the selected time range. Nodes can be services, databases or messaging systems, and a node appears only if a caller-callee pair is seen. Cross-service edges need trace-context propagation. — [SigNoz Service Map docs](https://signoz.io/docs/userguide/service-map/)
- Visual encoding: node color shows errors on incoming calls (red means at least one error span); node size shows relative incoming call rate. Hovering an edge shows P99 latency, req/s and error %. Edge color carries no meaning, and animated particles show direction only. — [SigNoz Service Map docs](https://signoz.io/docs/userguide/service-map/)
- Access is through "Service Map" in the left navigation. Filters: environment dropdown, and search only on `deployment.environment` and `k8s.cluster.name`. — [SigNoz Service Map docs](https://signoz.io/docs/userguide/service-map/)
- Limitations: "The map has no drill-down. Clicking nodes or edges opens nothing." Outbound-only services always show minimum size and green. Isolated services do not appear. — [SigNoz Service Map docs](https://signoz.io/docs/userguide/service-map/)
- SigNoz is actively released: v0.150.0, 2026-11-13 (GitHub API). — [SigNoz/signoz](https://github.com/SigNoz/signoz)
- Jaeger UI has a Dependencies section with a DAG view, disabled above `dependencies.dagMaxNumServices`. — [Jaeger frontend/UI config](https://www.jaegertracing.io/docs/2.10/deployment/frontend-ui/). Its Monitor tab (RED metrics) needs the SpanMetrics connector plus a PromQL store, or Elasticsearch/OpenSearch. — [Jaeger SPM](https://www.jaegertracing.io/docs/2.10/architecture/spm/). Latest Jaeger v2.23.0 (2026-11-05, GitHub API).
- Kiali's traffic graph is the strongest "click an edge" service map, but it needs Istio. — [Red Hat developers](https://developers.redhat.com/topics/service-mesh/)
- Radar's Traffic view gives a live service-to-service map, but only with Hubble, Caretta, Istio or Beyla installed. — [skyhook-io/radar](https://github.com/skyhook-io/radar)

### Inferences
- For the demo, the SigNoz Service Map is the zero-install answer for "traffic between services". The Temporal-based flow (API → Temporal → agent/ingest workers → gateway → Ollama, Postgres, SeaweedFS) appears only where trace context propagates across the Temporal hops. If the workers show as disconnected islands, the cause is missing context propagation (for example the Temporal OTel interceptor), not the map.
- The map has no drill-down, so the presenter should pair it with SigNoz Services → service detail → Traces → a flame graph, for the "go inside" moment.
- CLAUDE.md lists a user decision for SigNoz only (Jaeger removed), though the earlier topology note still mentions "Jaeger fed by two OTel collectors". Adding Jaeger back just for its DAG would conflict with that decision.

### Gaps
- Did not verify how Jaeger v2 computes dependencies for memory/Badger storage versus Elasticsearch (spark-dependencies job). The fetched page was silent.
- Grafana's node graph panel was not researched (Grafana was removed by user decision, so it is low priority).
- Did not confirm the exact SigNoz version deployed in this repo, or whether the map renders well with the project's ~10 services.

## Which tool gives the best "click to go inside" experience for a live demo?

### Takeaway
Use **Headlamp** for the cluster drill-down (Cluster → Nodes → Namespaces → Workloads → Pod → Containers/logs/shell, plus the Map graph), next to the **SigNoz Service Map** for traffic, with SigNoz trace detail for depth. KubeView is a good lightweight, read-only graph alternative. k9s (`:xray`, `:pulses`) is a strong terminal backup if the browser misbehaves.

### Cited Findings
- Headlamp Map: interactive graph, click a node to open its details in a side panel, hover for a preview, with search and filter. — [Headlamp Map view blog](https://headlamp.netlify.app/blog/2025/01/17/making-sense-of-kubernetes-with-headlamps-map-view)
- Kubernetes Dashboard's maintainers point users to Headlamp. — [kubernetes/dashboard](https://github.com/kubernetes/dashboard)
- KubeView: health-colored graph, click for a side panel and pod logs, read-only. — [benc-uk/kubeview](https://github.com/benc-uk/kubeview)
- Radar: Issues → open a failing resource → Topology, Timeline and detail drawer (events, logs, YAML). — [skyhook-io/radar](https://github.com/skyhook-io/radar)
- k9s `:xray` tree for deployments, services and pods, and `:pulses` live view. — [k9s commands](https://k9scli.io/topics/commands/)
- SigNoz Service Map: no click-through. — [SigNoz docs](https://signoz.io/docs/userguide/service-map/)

### Inferences
- Suggested demo flow: Headlamp Map filtered to namespace `antara` shows Deployments/StatefulSets → ReplicaSets → Pods, with the two pods per service. Switch to the Nodes list to show the pods spread across `1b2af8a4fe4f` and `antara-worker`. Click an agent-worker pod for containers, logs and events. During chaos (kill a worker), the pod turns red, a replacement appears live, and SigNoz shows the error rate spike on the edge.
- No tool found gives a single "nodes contain pods" nested-box view like kube-ops-view did (archived 2020). Headlamp's Nodes page and pod list (filtered by node) are the closest maintained equivalent.
- All recommended tools (Headlamp, KubeView, k9s, Freelens, SigNoz) run without accounts or SaaS. Images must be pre-pulled because the cluster blocks egress.

### Gaps
- Did not test any of these on the actual k3s/Colima cluster. Rendering performance with 34 pods is unverified.
- No first-hand source compares beginner comprehension across these tools. The ranking above is an inference.
