# Antara developer guide

## Run it locally

Prerequisites: Docker with the Compose plugin, and a model server for chat and embeddings. Ollama on the host works:

```bash
ollama pull qwen2.5:7b-instruct
ollama pull nomic-embed-text
docker compose -f deploy/compose/docker-compose.yml up -d --build
```

Add `--profile auth` to also start Keycloak, and set `AUTH_MODE=oidc` to make the API require its tokens.

| Service | URL |
| --- | --- |
| Web app | http://localhost:8000 |
| API docs | http://localhost:8000/docs |
| Model gateway | http://localhost:8088/healthz |
| Temporal UI | http://localhost:8233 |
| Keycloak (auth profile) | http://localhost:8180, users alice, bob, carol, dave with password `antara-dev` |
| Postgres (app) | localhost:5433, user/password/db `antara` |
| Object store (S3) | http://localhost:8333, key `antara` / `antara-secret` |

The compose setup has no tracing backend; observability (SigNoz) runs in the cluster.

The gateway forwards to Ollama on the host at `http://host.docker.internal:11434/v1`. Point it elsewhere with `LLM_UPSTREAM_URL` and `EMBED_UPSTREAM_URL`.

The schema files in `deploy/sql` only run on an empty database. After pulling new schema files, reset the local data with `docker compose -f deploy/compose/docker-compose.yml down -v`. `009_service_desk.sql` is additive and safe to run on a live database instead: `psql -U antara < deploy/sql/009_service_desk.sql` (on the lite stack, through `docker compose -p antara-lite ... exec -T app-db`).

### Lite stack for UI/UX review

A laptop-sized stack (tested on a 16 GB Mac). `scripts/lite.sh up` builds the web app, then starts 18 small containers with memory caps: the app services, the 1.5B chat model and the embedding model in an Ollama container, and SigNoz (ClickHouse, its keeper and metastore, the server and the ingester). Nothing has to be installed on the Mac except Docker and Node.js. `scripts/lite.sh seed` loads the demo documents and `scripts/lite.sh demo` resets the requests and seeds the demo scenarios, like `scripts/demo-data.sh fresh`.

| What | Where |
| --- | --- |
| Helpdesk | http://localhost:8010 |
| Operations controls (erin · SRE) | http://localhost:8010/#operations |
| Operations dashboards | http://localhost:8010/ops, which opens SigNoz; `admin@antara.local` / `Antara-Observe-2026!` |
| SigNoz | http://localhost:8301/signoz |
| Temporal UI | http://localhost:8243 |

Every port is bound to 127.0.0.1. The chat model is `qwen2.5-lite`: `qwen2.5:1.5b` with its thread count fixed at 6. Without the cap llama.cpp starts one thread per core, fights the other containers for CPU and slows from about 90 to under 1 token a second. `NO_SIGNOZ=1 scripts/lite.sh up` leaves SigNoz out and saves about 2.5 GB; answers still work, but the dashboards, traces and the per-answer network check do not. To use Ollama on the Mac instead of the container, set `LLM_UPSTREAM_URL=http://host.docker.internal:11434/v1`.

Compared with k3s there is no GPU lane, reconciler schedule, KEDA or NetworkPolicy, so the chaos actions are off and **the boundary shows Open: containers can reach the internet**. `python -m evals.ux --api http://localhost:8010` (after `scripts/lite.sh demo`) walks every journey. `scripts/lite.sh down` stops it and `scripts/lite.sh reset` also deletes its data.

### Web app

The helpdesk is a React app in `web/` built with [assistant-ui](https://www.assistant-ui.com/) (the chat thread, composer, messages and markdown) and the shadcn/ui components assistant-ui is built on (sidebar, cards, dialogs, tables, forms). The chat uses assistant-ui's external-store runtime over Antara's own API: a question starts a Temporal agent run, and the message follows it by polling, so answers survive a reload or an outage. `npm run build` in `web/` writes it to `api/static/app`, which the API serves at `/`; the Dockerfile builds it too. For live reload, run `npm run dev` in `web/` (it proxies the API on :8010) and open http://localhost:5173. The demo people and suggested questions live in `api/static/suggestions.json`, shared by the app, `scripts/warm.py` and the tests. Chats are assistant-ui threads saved per person in the browser (each question in them is a server-side run). Clicking a document, or a source under an answer, opens it in a side panel (`/documents/{id}/content` for the text, `/documents/{id}/file` for the original); clicking a ticket under My requests opens its description and the whole conversation with the service desk, where the requester can reply (`/me/tickets/{id}`). The look lives in the theme tokens in `web/src/index.css`.

## Demo identities

In header mode the web app has an identity picker, and API calls send `X-User-Id` and `X-User-Groups`.

| User | Groups | Can |
| --- | --- | --- |
| alice | employees | Ask, upload, request access |
| bob | contractors | Ask; cannot see employee-only documents or request access |
| carol | managers, employees | Approve or deny access requests |
| dave | security-leads, employees | Decide requests after they escalate |
| sam | service-desk, employees | Work the Service desk queue: take tickets, reply, resolve |

## Smoke test

```bash
curl -X POST localhost:8000/documents -H 'X-User-Id: alice' -H 'X-User-Groups: employees' \
  -F groups=employees,contractors -F 'file=@policy.txt;type=text/plain'
curl -X POST localhost:8000/agent/runs -H 'X-User-Id: alice' -H 'X-User-Groups: employees' \
  -H 'content-type: application/json' -d '{"question": "How do contractors get VPN access?"}'
curl localhost:8000/agent/runs/<run_id>
curl localhost:8000/approvals -H 'X-User-Id: carol' -H 'X-User-Groups: managers'
```

## Load test

```bash
python -m loadtest.burst --docs 200 --questions 50 --concurrency 50
```

## Local Kubernetes (the demo setup, $0)

Kubernetes runs inside Docker, so nothing extra is installed on your machine. Give Docker at least 8 CPUs and 16 GB first (Colima: `colima start --cpu 8 --memory 16`).

The cluster has two k3s nodes and every service runs one copy on each (34 pods): stateless services serve from both, the databases and object store run a primary on node 1 with a streaming standby on node 2, Temporal runs two clustered servers, and Ollama runs a primary and a standby behind the gateway. See [DECISIONS.md](DECISIONS.md) §5. Node 2 is tainted so only Antara's own pods run there. `scripts/local-cluster.sh` starts both nodes (and raises the VM's inotify limit, which two nodes need).

`scripts/setup.sh` does all of the steps below in order, including loading the demo documents with `scripts/seed.sh`, and is safe to run again. The individual steps:

```bash
scripts/local-cluster.sh
export KUBECONFIG=$PWD/deploy/local/.kube/kubeconfig.yaml
kubectl apply --server-side -f https://github.com/kedacore/keda/releases/download/v2.17.2/keda-2.17.2.yaml
scripts/local-deploy.sh
kubectl -n antara delete networkpolicy default-deny
for pod in ollama-0 ollama-1; do kubectl -n antara exec $pod -- ollama pull qwen2.5:1.5b; kubectl -n antara exec $pod -- ollama pull nomic-embed-text; done
scripts/local-deploy.sh
```

SigNoz (traces, metrics and alerts in one place) is at `/signoz`, with no login: it runs in impersonation mode, so every visitor is an administrator. The two OpenTelemetry collectors send it every span, and its own collector scrapes every pod annotated `prometheus.io/scrape`. A log collector on each node (DaemonSet `log-collector`) tails the pods' log files and sends every line to SigNoz Logs, with the container name as the service. `/ops` opens the **Antara operations** dashboard in SigNoz (traffic, latency and errors per service, Temporal workers and queue backlog, the model gateway, the ops event log and warnings), created by `python3 scripts/signoz_dashboards.py`. The actions SigNoz cannot run (incidents, egress checks, chaos, the reconciler, request lookup) are on the helpdesk's Operations page, for operators. The Temporal UI is at `/temporal`, read-only, also with no login. Anyone who can reach the app can read both, including every question and answer in the Temporal UI.

Alerts: `python3 scripts/signoz_alerts.py` creates nine SigNoz alert rules (queue backlog, API and model-gateway 429s, pod restarts, containers not ready, gateway errors, slow model calls, stuck documents, failing approval activities) and a webhook channel that posts them to `http://api:8000/alerts/signoz`. The API accepts them only with the shared secret, kept in the optional `antara-alerts` Secret:

```bash
kubectl -n antara create secret generic antara-alerts --from-literal=ALERT_WEBHOOK_SECRET="$(openssl rand -hex 32)"
kubectl -n antara rollout restart deployment/api
kubectl -n antara port-forward pod/signoz-0 28080:8080 &
ALERT_WEBHOOK_SECRET="$(kubectl -n antara get secret antara-alerts -o jsonpath='{.data.ALERT_WEBHOOK_SECRET}' | base64 -d)" \
  python3 scripts/signoz_alerts.py --signoz http://127.0.0.1:28080/signoz
```

The GKE deploy runs the last step itself once the Secret exists. Alerts appear on the helpdesk's **Alerts** page (operators and security leads), deduplicated by fingerprint, with acknowledge, assign, silence and open incident. Its On-call tab sets which email addresses and phone numbers are paged at which severity. Pages go out through the notifier: email over SMTP and SMS over a Twilio-compatible API (`SMS_ACCOUNT_SID`, `SMS_AUTH_TOKEN`, `SMS_FROM_NUMBER`, optional `SMS_API_URL` in the `antara-channels` Secret); without them they land in the Integrations preview.

SigNoz is rendered from its Helm chart into plain manifests by `scripts/render-signoz.sh` (rerun it after changing `deploy/signoz/values.yaml`). ClickHouse needs a small helper binary at start; it is baked into a local image (`deploy/signoz/udf`, checksum-pinned) instead of being downloaded, because pods cannot reach the internet.

Pods cannot reach the internet: a default-deny NetworkPolicy allows traffic only between pods in the namespace, to cluster DNS, and to the Kubernetes API on private addresses. Downloading the models is the one step that needs the internet, so it lifts the policy for the download and `scripts/local-deploy.sh` puts it back. Models stay on the Ollama volume afterwards.

To crash node 2 for real, `scripts/local-cluster.sh stop-worker`; `scripts/local-cluster.sh start-worker` brings it back and rebalances the request path.

The app is at http://localhost:8000. `scripts/local-deploy.sh` rebuilds and rolls out after every code change. `python3 scripts/smoke.py` then clicks every button through the API (pages, questions as each demo user, ticket, approval, incident, upload and delete, and every ops console action with its recovery) and prints PASS or FAIL for each; it needs only the standard library. Add `--flood` to include a small flood. Demo documents are in `demo/policies/`; `python scripts/ask.py "question" --user alice --groups employees` runs one question from the terminal.

## Optional: IBM Instana alongside the built-in monitoring

Instana can receive the same traces as SigNoz, for a trial of an enterprise APM. It is off by default. **While it is on, monitoring data (span names, HTTP routes and status codes, timings, workflow IDs, Kubernetes inventory; checked: no question, answer or document text) leaves the network for IBM's cloud**, so turn it off before showing "nothing leaves the network".

1. Start a 14-day trial at https://www.ibm.com/products/instana and open **More > Agents > Installing Instana Agents** to find the agent key and the endpoint host for your region (for example `ingress-red-saas.instana.io`).
2. `cp deploy/instana/agent.env.example deploy/instana/agent.env` and fill in both values. The file is git-ignored.
3. `scripts/instana.sh enable` installs the Instana agent (Helm chart 2.0.55, run through Docker, so nothing is installed on your machine) in its own `instana-agent` namespace, one per node, and adds Instana as a third trace destination of the OpenTelemetry collectors. Only the collectors get a new network rule, and only to the agent on port 4317.
4. `scripts/instana.sh status` shows whether it is on; `scripts/instana.sh disable` removes everything and restores the sovereign setup.

The agent downloads its sensors, including the OpenTelemetry receiver, from the Instana backend at start, so it only accepts traces with a valid key. On Kubernetes-in-Docker it also needs shared mounts and a machine ID on each node; `scripts/local-cluster.sh` prepares both. The agent adds about 0.9 GB of memory.

## Connect an identity provider (SCIM 2.0)

Antara accepts SCIM 2.0 provisioning at `https://<host>/scim/v2`, so Microsoft Entra ID, Okta or Google Workspace can create, change and remove people. On-premises Active Directory connects through Entra ID: sync AD to Entra with Entra Connect (or Cloud Sync), then provision from Entra to Antara. Every SCIM change starts the same joiner, mover or leaver workflow as the People page.

1. Make a long random token and store it as the `SCIM_TOKEN` setting on the API pods (a Kubernetes secret). While it is unset, every SCIM call gets 401.
2. In Entra ID: **Enterprise applications > New application > Create your own application** (non-gallery). Open **Provisioning**, set mode **Automatic**, Tenant URL `https://<host>/scim/v2`, Secret Token = the `SCIM_TOKEN` value, then **Test Connection**.
3. Check the attribute mappings under **Provisioning > Mappings > Provision Microsoft Entra ID Users**:

| Entra attribute | SCIM attribute | Becomes in Antara |
| --- | --- | --- |
| `userPrincipalName` | `userName` | Sign-in name; the part before `@` becomes the user id (an existing person with that id is linked, not duplicated) |
| `objectId` | `externalId` | Link back to the Entra object |
| `Switch([IsSoftDeleted]...)` (default) | `active` | `false` runs the leaver workflow |
| `displayName`, `givenName`, `surname` | `displayName`, `name.givenName`, `name.familyName` | Name |
| `jobTitle` | `title` | Title |
| `mail` | `emails[type eq "work"].value` | Email |
| `department` | enterprise `department` | Department, which decides birthright access |
| `manager` | enterprise `manager` | Manager, who approves requests and inherits a leaver's work |
| `employeeType` | `userType` | `contractor`, `guest` or `vendor` starts as a contractor; anything else as an employee |

4. To drive roles from Entra groups, provision groups too. A group whose display name is an Antara role (`employees`, `contractors`, `managers`, `security-leads`, `people-ops`, `service-desk`, `operators`, `executives`, `auditors`) sets that role for its members. Map other names with `SCIM_GROUP_ROLES`, a JSON object such as `{"SG-Finance-Managers": "managers"}`. Other groups are stored with their members but grant nothing.
5. Assign users and groups to the application and start provisioning. Entra syncs about every 40 minutes; **Provision on demand** pushes one person now.

What each change does:

| SCIM change | Workflow | Effect |
| --- | --- | --- |
| New active user | Joiner | Birthright access for their department and role through the normal grant path, and a welcome notification |
| Department, manager or role group changes | Mover | New birthrights now; access only the old department justified is removed after `LIFECYCLE_OVERLAP_SECONDS` (default 300); open requests move to the new manager |
| `active: false` or DELETE | Leaver | Sign-in disabled, every grant revoked on the real systems, pending requests cancelled, owed approvals, owned resources and reports handed to the manager, report to security leads |

DELETE is a soft delete: the person stays in the directory as inactive so the audit trail keeps their name. Every step is recorded once per event, so Entra retries and repeated syncs are effectively-once. Okta takes the same URL and token: enable SCIM provisioning on the app integration with HTTP header (bearer) authentication. Google Workspace auto-provisions only to its catalogue apps, so it needs a SCIM bridge in between. Supported: `eq` filters on `userName`, `externalId` and `id` (groups: `displayName`), paging, PATCH with or without paths (including Entra's capitalised ops and `"False"` strings), `excludedAttributes=members`, and the discovery endpoints `ServiceProviderConfig`, `ResourceTypes` and `Schemas`.

New people on the GKE deployment also need a persona service account named by `LIFECYCLE_PRINCIPAL_TEMPLATE` (default `persona-{user_id}@antara-273-gke.iam.gserviceaccount.com`) before grants on cloud systems can be applied.

## Checks

Read [AGENTS.md](../AGENTS.md) first: services hold the rules, adapters hold the I/O, and every change is test-first.

| Command | What it proves | Needs |
| --- | --- | --- |
| `scripts/check.sh` | Lint, format, unit and workflow tests, 100% coverage of business logic | Docker |
| `scripts/integration.sh` | Every Postgres adapter against a real pgvector database | Docker |
| `python -m evals.run` | Model behaviour: right answers, right citations, no leaks, no invented confirmations | A running stack with models |
| `python -m evals.run --cases evals/demo.json` | The 74 questions most likely in the live demo, across every user and harness layer, including multi-fact questions that must contain every fact. Run it before every demo | A running stack with the demo documents |
| `python -m evals.ux` | 21 persona journeys in a real browser: what each role can see and click, approve and deny round trips, the scope the approver sees, refusals, redaction, incident status, upload and delete, reload, phone layout, the Operations page and the SigNoz hand-off | A running stack seeded with `scripts/demo-data.sh fresh`, and `pip install -e '.[ux]'` |

The eval suite must stay at 100%. When you find a new hallucination, add a case to `evals/cases.json` that reproduces it, watch it fail, then fix the harness.

## Frozen contracts

Everything in `common/` is shared by all four slices. Change it only after the team agrees.

| File | Holds |
| --- | --- |
| `common/names.py` | Workflow, activity, signal, query and error names |
| `common/queues.py` | Task queues: `ingest-cpu`, `ingest-gpu`, `agent`, `tools`, `reconciler` |
| `common/models.py` | Every payload passed through Temporal, plus `ChunkResult` and `UserContext` |
| `common/llm.py` | `LLMProvider`, the one client for chat and embeddings |
| `deploy/sql/` | App database schema, applied in file order |

## What each part does

Each person owns one part: its code, its tests, its promises and its live demo moment. Commit your own work, in your own folders, under your own git name. Changes to someone else's part need a review from its owner.

| Folder | Owner | Holds |
| --- | --- | --- |
| `agent/`, `evals/` | Ranadhir | Agent loop, triage router, incident storm dedup, answer cache, approvals with escalation, tool registry, effectively-once tool ledger, model evals |
| `ingest/`, `demo/` | Prajval | Ingest workflow, CPU/GPU dispatcher, embedding fan-out, version publishing, permission-filtered search, deletion, demo documents |
| `api/` (except `api/ops/`), `gateway/`, `reconciler/` | Vinayak | API with backlog-based 429s, auth, helpdesk web app; gateway limits and metrics; reconciler schedule and repairs |
| `deploy/`, `api/ops/`, `loadtest/`, `scripts/` | Manoj | Compose and k3s manifests, KEDA, GPU and model serving, NetworkPolicies, observability, AWS scripts; ops console, chaos actions and flood |

Shared by everyone, reviewed by Ranadhir: `common/`, `deploy/sql/`, `tests/fakes.py`, `AGENTS.md`.

| Owner | Promises they present | Live demo moment |
| --- | --- | --- |
| Ranadhir | 1 async messaging, 5 reliable messaging, 7 failure recovery, effectively-once tools, incident fan-out/fan-in | Kill the agent worker mid-question; the answer still arrives |
| Prajval | 6 retries, 10 GPU lane with CPU fallback, data lifecycle | Lose the GPU lane; a new document is still READY via CPU |
| Vinayak | 3 load balancing, 4 backpressure, 8 state reconciliation | Flood: 429s from both API replicas and the model gateway; corrupt the index and watch it repair |
| Manoj | 2 independent scaling (KEDA), 9 distributed monitoring | Worker pods scale out under the flood on the ops console and in SigNoz |

### Next tasks by owner

| Owner | Task | Course module |
| --- | --- | --- |
| Ranadhir | Incident command: status updates to reporters and auto-close; send the updates through a transactional outbox so none is lost or sent twice | 4, 9 |
| Prajval | Seed script that uploads `demo/policies/` with the right groups for each document | 2 |
| Prajval | Fencing on document versions: activate a version only if it is newer than the active one, so a slow, stale ingest can never replace a newer document | 7, 9 |
| Vinayak | Separate the rules in `api/runs.py` and `api/auth.py` from Temporal and FastAPI, then add both to `tests/test_architecture.py` | 4 |
| Vinayak | Circuit breaker in front of the model: stop calling it after repeated failures, then let one trial call through before reopening | 4, 6 |
| Vinayak | Demo UI: helpdesk and ops console side by side, with guided steps | — |
| Manoj | Automated chaos suite that runs every chaos action and prints the measured numbers | 6 |
| Manoj | CI on GitHub Actions: `scripts/check.sh` on every push | 2 |
| Manoj | Rehearse the demo twice with `docs/DEMO.md`, time each act, fix the script where reality differs, and record a backup video | — |
| Manoj | Resource requests and limits on every app pod, and run the image as a non-root user | 2, 6 |
| Manoj | SigNoz alert rules and paging: pods not ready, queue backlog growing, 429 rate, model down | 6 |
| Manoj | Backup and restore drill for the app database, measured against the 15-minute RPO | 8 |
| Vinayak | Per-user rate limit, so one user cannot use up the shared admission budget | 4 |

Already built from the course, for the report: graceful worker shutdown with activity heartbeats (module 6), and self-revoking access as a lease whose durable timer runs the compensating revoke (modules 7 and 9).

Everyone shares the report and slides; each person writes the section for the promises they present. If you use an AI coding assistant, point it at [AGENTS.md](../AGENTS.md): business rules stay in `services.py` behind `ports.py`, and every outside system is reached through an adapter, so any component can be swapped later. `tests/test_architecture.py` enforces this: it fails if a service or port imports anything but the standard library, `common/models.py`, `common/names.py`, `common/queues.py` or other business logic. Add each new service or port file to its list.

AWS deployment steps are in [deploy/aws/README.md](../deploy/aws/README.md).
