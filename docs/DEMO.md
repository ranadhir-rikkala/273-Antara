# Demo script (about 14 minutes)

Two browser windows side by side: the **helpdesk** (`http://localhost:8000`) on the left, the **operations console** (`http://localhost:8000/ops`) on the right. Every number quoted below was measured; see [RESULTS.md](RESULTS.md).

## Demo roles

The user picker uses ITSM role names. The access groups behind them are unchanged.

| User | Role | Group | Can do |
| --- | --- | --- | --- |
| alice | User | employees | Ask, file tickets, request access, report incidents |
| bob | Contractor | contractors | Ask; sees only documents shared with contractors and cannot request access |
| dave | Security lead | security-leads | Restricted security runbooks, approve escalated requests, publish documents |
| carol | Manager | managers | Approve access requests |
| sam | Service desk | service-desk, employees | Service desk queue: take, reply to and resolve tickets, including answers handed over with Get a person |
| erin | SRE | operators, employees | Operations console (incidents, chaos experiments, egress proof), security runbooks (secrets, vault, open vulnerabilities), publish documents |

## Pre-flight (30 minutes before)

1. Mac plugged in, sleep off: `caffeinate -d` in a terminal.
2. Cluster up: `colima start --cpu 8 --memory 16 && scripts/local-cluster.sh`, then `kubectl -n antara get pods` until all 34 are Running. The console's Cluster panel should show Node 1 and Node 2 both Ready with 17 pods each.
3. Warm up and verify: `python -m evals.run --cases evals/demo.json` must print **74/74**. This also warms the model. Eval cases ask as `eval-*` users and resolve incidents only they opened, but their outage reports would join open demo incidents, so run the evals before step 5.
4. Suggested answers are ready on their own. The `answer-keeper` job runs after every deploy and daily at 09:00 UTC, asking every suggestion and every Browse question once as each demo user. Answers stay cached for a week, or until a document they cite changes. The run takes about 20 minutes after a fresh deploy, and later runs take seconds. Check with `kubectl -n antara logs job/<newest answer-keeper job>`. To refill by hand, run `kubectl -n antara create job --from=cronjob/answer-keeper answer-keeper-now`. It never files tickets, access requests or incidents.
5. Load the demo story (about 5 minutes): `scripts/demo-data.sh fresh` clears tickets, approvals, incidents and the event log, then plays [demo/scenarios.json](../demo/scenarios.json) through the public API: six colleagues report the VPN outage (one incident, with a service desk update), an email outage that is already resolved, a phishing report, five tickets, and access requests (three waiting for carol, one approved, one denied, a contractor's refused). Run it within an hour of going live: a new outage report joins an open incident only while that incident has had activity in the last 60 minutes. Pending requests escalate to dave after 2 minutes, which is part of the story.
   Check the UI with `python -m evals.ux` (needs `pip install -e '.[ux]'` and `playwright install chromium` once): 16 journeys walk each persona through the helpdesk and the console.
6. Open both windows and hard-refresh (Cmd+Shift+R). On the console, check that the guardrails panel says "0 requests left the cluster" (it checks by itself on load) and that **See it fail** says Sealed.
7. Open SigNoz (`/signoz`, no login) in a tab: Services for the overview, Traces for one question end to end.
8. Keep a screen recording of a full run as a backup.

## Run of show

| Time | Act | Do | Say / point at |
| --- | --- | --- | --- |
| 0:00 | **Problem** | — | "Companies want an AI helpdesk, but they can't send internal documents to OpenAI. Antara answers from company documents, respects who may see what, and nothing leaves the network. It's a distributed system: ten mechanisms from the course, live." |
| 1:00 | **Start a lease early** | Helpdesk as **alice**: **More** → *I need read access to the production database…* When it asks how long, click a duration chip. Switch to **carol**, Approve in the inbox. | "Access needs a manager. The request waited durably in a Temporal workflow. Note the answer: it ends automatically in 3 minutes. We'll come back to it." (M5, M9) |
| 2:30 | **Grounded answers** | Back to **alice**: click **Prod cluster access**. Open the sources, then click the **AI guardrails** line. | Collapsed it reads "✓ All checks passed"; open, it shows network, access, grounding, filters, actions. "Every check is code, not the prompt." |
| 3:15 | **Access control** | Still as **alice**: click **Open vulnerabilities** (a security-only question). | Locked chip; answer "couldn't find"; receipt: "Refused: no permitted source". "Permissions are applied inside the vector search, before ranking." (OWASP LLM08) |
| 3:45 | **Secrets** | Switch to **dave**: click **Signing key**. | `[redacted]`, and the guardrails line shows a blue shield: "Secret redacted". |
| 4:15 | **Nothing leaves** | Console: let the professor type any site into **Try any address**. Then **Open boundary for 60 s**; the headline turns red within seconds. Click **Seal now** (or let it seal itself). Helpdesk: **View trace** on any answer. | "Inside the cluster it is stopped in under a millisecond; your browser reaches the same site, so only the cluster blocks it. The rule is read live from Kubernetes. When I open the boundary the check turns red by itself, so green is a real result, not a label." The trace shows API → Temporal → agent → gateway → model, all internal. |
| 5:15 | **Failure recovery** | Helpdesk (alice): ask *How long must my password be?* Immediately, console: **Terminate agent pod** → Run. | On the Cluster map the agent card turns red with a "Killed" pod and an amber replacement starting; it stays visible for 6 s. The answer still arrives, and the Failure recovery row shows "agent recovered in N s". (M1, M7) |
| 5:45 | **Node failure** | Helpdesk: ask any question. Console: **Drain node 2** → Run. Then **Restore node 2**. | Node 2 turns amber "Drained"; the digits on the api, agent and tools squares change from 2 to 1 as the pods move; the answer still arrives. Restore puts one copy back on each node. "The request path runs one copy per node, so a machine can go away." (M3, M7) |
| 6:30 | **Retries** | Console: **Model outage for 30 s** → Run. Helpdesk: ask *What disk encryption do we use on Macs?* | Health shows Model: Down, then Healthy. The answer arrives after the outage (~37 s). (M3, M6) |
| 7:45 | **GPU lane** | Console: **Disable GPU lane** → Run. Helpdesk: **Upload document** (any small `.md`). Then **Restore GPU lane**. | The Event log shows the experiment; the document is READY in ~20 s via CPU. "Capability-aware scheduling: GPU first, CPU after 20 seconds." (M6) |
| 9:00 | **Reconciliation** | Console: **Corrupt vector index** → Run. | Within ~30 s the Event log shows the repair; the State reconciliation row stays at 0 stuck. (M4, M8) |
| 10:00 | **Lease revoked** | Console: Event log. | "The 3-minute lease from the start has ended: a durable timer revoked it. That timer survives even a full node restart; we measured it." (M7, M9) |
| 10:30 | **Scale and backpressure** | Console: **Load test** → Run. Switch to the SigNoz tab after 30 s. | Cluster map: the dashed slots fill as KEDA adds pods (ingest 1→4, agent 2→4). The Backpressure row shows how many requests were asked to retry in the last minute: overload gets a polite 429, not a crash, and the row goes back to "Not needed" a minute after the flood drains. (M2, M3, M4, M6) |
| 12:30 | **Close** | Show [SECURITY.md](SECURITY.md) or the slide. | OWASP LLM Top 10: 10/10. Measured results. Limits: database failover is manual and node 1 holds the control plane; the production path is managed Postgres with automatic failover and nodes across zones. |

**Optional finale (30 s):** turn off the Mac's Wi-Fi and ask one more question. It still answers.

## The helpdesk loop (2 extra minutes, after Grounded answers)

| Act | Do | Say / point at |
| --- | --- | --- |
| **Trust badge** | Helpdesk sidebar as **alice**. | The badge is the cluster's own egress check, not a label: "Sealed: nothing leaves". Open the boundary from the console and it turns red here too. |
| **Approve with evidence** | As **carol**, open **Approvals**. | The card quotes alice's reason, how long it waited and how long access lasts; leave a note. Locally the lease is 3 minutes, so there is no day picker; on AWS carol picks 1–30 days, never more than policy. |
| **Close the loop** | As **alice**, open **My requests**. In the chat, the access request shows a live card. | Status moves Waiting on a manager → Active with its end time; carol's note is shown. The card is A2UI built by the harness from workflow state; the model never writes UI. |
| **Get a person** | As **alice**, ask anything, click **Get a person**. Switch to **sam** → **Service desk**: **Take it**, reply, **Reply and resolve**. Back to alice → **My requests**. | One ticket per answer, with the question and the answer attached, an SLA by priority, and sam's reply in front of alice. |
| **Ops at a glance** | Console **Overview**, then **Observability** → paste a request ID. | Service health on top (approvals, tickets nobody took, incidents); the lookup shows one request's requester, status, sources, tools and guardrails, with its Temporal history. |

## If something goes wrong

| Symptom | Do |
| --- | --- |
| An answer takes more than 20 s | Say "the model is on a laptop CPU" and click a sample you already asked; it comes from the cache in under 2 s. |
| An experiment errors | Skip it and point at [RESULTS.md](RESULTS.md) for the measured value. |
| The console says "Connecting" | `kubectl -n antara get pods`; if pods restarted, wait 60 s. |
| Everything is down (Mac slept) | Rerun the pre-flight step 2 (the system recovered in 52 s in testing), or switch to the recording. |
| My requests or Service desk shows an error after upgrading an existing cluster | `scripts/migrate.sh k3s` (schemas 009 and 010 are applied in place; `scripts/local-deploy.sh` runs it). |
| The flood slows everything | Expected. Do the flood last; it drains in about 6 minutes. |

## Questions to expect

| Question | Short answer |
| --- | --- |
| Why Temporal and not Kafka or RabbitMQ? | Our hard parts are durable timers, waiting for approvals, retries and resuming half-finished work. Temporal gives those plus task queues with competing consumers and backlog-based scaling. Kafka would add an event log we do not need. See [DECISIONS.md](DECISIONS.md) §1. |
| What happens if Postgres dies? | Each database streams to a hot standby on the other node (lag 0 bytes; a write on the primary is readable on the standby within a second). If the standby's node dies, the primary carries on and the standby catches up from its replication slot when it returns. If the primary dies, new work waits and nothing is lost; promoting the standby is a manual step locally. Production uses managed Postgres with automatic failover. |
| What if every agent worker dies? | Show it: console **More** → **Stop all agent workers** → Run, then ask any question. Within ~10 s the helpdesk says the assistant is temporarily unavailable, the question is saved and will be answered automatically (it survives a page reload). The console shows a red banner: questions held in Temporal, why there are no workers, what happens next. Click **Restore agent workers**: the question is answered about 5 s after a worker starts, marked "waited N s during an outage", and the Event log records "worker back after N s". |
| What if a whole machine dies? | Show it from a terminal: `scripts/local-cluster.sh stop-worker`. Node 2 turns red "Not responding" after ~40 s and its pods show ✕; requests keep working because Traefik retries on the copy on node 1 (measured: 1 failure in 65 requests). `scripts/local-cluster.sh start-worker` brings it back and rebalances. With every service doubled, a cold crash of node 2 failed 0 of 91 page requests and every question was still answered. Losing node 1 is still an outage: the control plane and database primaries live there. |
| Why are the suggested answers instant? | A semantic answer cache in Postgres: a question close enough to one already answered (cosine ≥ 0.95) returns the stored answer without calling the model. It is keyed by the asker's groups, so a contractor never gets an employee's cached answer, and an entry is dropped when a document it cites is deleted. A new question still takes 6–13 s on the CPU model. |
| Is it exactly-once? | No: effectively-once. Activities are at-least-once; idempotency keys make repeated tool calls return the stored result, and two simultaneous approvals produced exactly one grant. |
| How do you stop the model making things up? | If no permitted passage scores 0.6 or more, the model is never called. Every answer cites sources, and the eval suites check 90 questions. |
| Can a contractor see salaries? | No. The vector search filters by group inside the query; 12 eval cases check every sensitive fact as an unauthorised user. |
| How is load balanced? | Workers pull from their queue, so a busy pod simply doesn't take the next task; two API replicas sit behind a Kubernetes Service. The flood split refusals 26/7 and 33/15 across the replicas. |
| Is the GPU real? | Not on the laptop: the GPU lane runs on CPU locally. The scheduling and fallback are real; on AWS it runs on a GPU node. |
| Is the login real? | The demo trusts the user named in the request so one laptop can show five people. Real deployments use OIDC tokens. |
| How do you know nothing leaves? | A default-deny network policy, an on-demand check that tries OpenAI, Anthropic and Hugging Face from inside the cluster, a trace of every answer's calls, and pinned model and image digests. |
