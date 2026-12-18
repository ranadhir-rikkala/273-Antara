# Antara demo video: the pitch cut

A 12-minute recorded demo on the live GKE cluster, told as a product pitch. Every scene proves one of the ten promised mechanisms. The team's asks are all in it: real cloud resources with real RBAC, MCP for every workflow linked from the chat, Slack/Teams/email notifications, role change and org change.

| | |
| --- | --- |
| Link | https://34-29-253-243.sslip.io |
| Ops console | `/#operations` as **erin** · SigNoz at `/signoz` |
| Length | 12:00 (cold open 0:40, six acts, close 0:30) |
| Model | `qwen2.5:7b` on two Axion CPU nodes, in the cluster. No external AI calls |
| Login | Person switcher (header mode). Say so once; production uses OIDC |

## Where each team ask lands

| Ask | Scene | Real today? |
| --- | --- | --- |
| Real sandbox resources and real RBAC on them (Vinayak) | Act 2: a grant appears on a real GCE VM's IAM policy; Act 5 removes it again. Act 3: a department move changes a real bucket binding. Act 5: drift on a real bucket is found and removed | **Yes.** 29 per-person Google service accounts, 2 GCS buckets, 4 BigQuery datasets (incl. `analytics_sandbox`), a Pub/Sub topic, 2 VMs, Kubernetes RoleBindings in `northwind-apps` |
| MCP for all workflows, linked in chat (Vinayak, Manoj) | Act 5: **Connect via MCP** beside the chat box → Claude Code drives approvals, people, incidents, governance | **Yes.** 48 tools: helpdesk, knowledge, incidents, alerts, approvals, access, people (onboard/move/offboard), governance, audit, notifications |
| Email / Teams / Slack notifications (Vinayak, Manoj) | Act 4: incident card lands in Slack `#ops`. Integrations page shows the same notice for Slack, Teams, email and SMS | **Slack: yes**, webhook to `#ops` only. **Teams: not connected yet**, see [Before recording](#before-recording). **Email: preview only** (not connected, by choice) |
| Proper Slack message | Act 4: Block Kit card with header, facts and **Open in Antara** button | Yes |
| Role change and org change | Act 3: move Zoe from Engineering to Finance (preview shows every access change), then a role change routed manager → security lead | Yes |
| Script and video, VC / Steve Jobs pitch | This file | — |

## Cast

Suggested split. Each voice records its own acts, so takes can be redone one at a time.

| Presenter | Acts |
| --- | --- |
| Ranadhir | Cold open, Act 6 (one more thing), close |
| Vinayak | Act 2 (real access), Act 5 (MCP) |
| Manoj | Act 3 (people move), Act 4 (Slack) |
| Prajval | Act 1 (answers), Act 4 second half (alerts), montage under the close |

Personas used: **alice** (engineer), **bob** (contractor), **leo** (engineer), **carol** (Leo's manager), **dave** (CISO, security lead), **helen** (Head of People), **zoe** (data engineer), **erin** (SRE, operator), **maya** (CEO), **uma** (General Counsel, auditor).

## Before recording

### Must do (45 minutes before)

1. Power on: `deploy/gke/power.sh start`, then `export KUBECONFIG=~/273-Antara/deploy/gke/.kubeconfig` and wait for `kubectl -n antara get pods` to show everything Running.
2. **Do not run `scripts/demo-data.sh reset` or `fresh` on GKE.** It clears grants from the database but leaves the real Google Cloud bindings in place, which then show up as drift. The GKE data (29 Northwind people, 90 days of history, real grants) is already seeded.
3. Plant drift for Act 5: `scripts/plant-drift.sh up`, then `scripts/plant-drift.sh status` prints `bucket: True` and `topic: True`.
4. Clean state for the people in the story: Leo must not already hold `VM bastion-01`, Zoe must be in Engineering, Leo must not be an SRE. Check on People & roles; undo with the reverse move if a rehearsal left them changed.
5. Warm the answers: ask each Act 1 question once as the same persona. The second ask comes from the cache in under 2 s.
6. Connect MCP once in a terminal, so Act 5 starts from a connected client. Open the chat as **carol**, click **Connect via MCP**, copy the Claude Code command, run it, start `claude`, type `/mcp` and check **antara** is connected. Repeat as **dave** in a second terminal (each client acts as the person it was copied for).
7. Open Slack on `#ops` in its own window. Press **Send test** on the Slack card in **Integrations**: "Antara can reach you on Slack" must arrive.

### Should do: turn Teams on (10 minutes)

Today `deploy/gke/channels.env` only holds `SLACK_WEBHOOK_URL`. Add the Teams line below, then run `scripts/connect-channels.sh` (it restarts the notifier) and press **Send test** on each card in Integrations.

| Channel | Add | What then becomes real |
| --- | --- | --- |
| Teams | `TEAMS_WEBHOOK_URL=` a Teams Workflows "post to a channel when a webhook request is received" URL | Incident cards in the Teams channel (Adaptive Card) |
| Slack DMs (optional) | `SLACK_BOT_TOKEN` (scopes `chat:write`, `im:write`, `users:read.email`) and `SLACK_CHANNEL_OPS` | Approval and access DMs. Only works for people whose directory email is a real Slack user; persona emails are `@northwind.example`, so leave this off unless you change one persona's email to yours |

Email stays unconnected: show it in the **Preview gallery** only. Without Teams, do the same for Teams. Say "rendered exactly as it will be delivered", and never say Teams or email delivered something that went to preview.

### Screen layout

- Left, 60%: browser on the app, zoom 110%, bookmarks bar hidden, night theme off.
- Right, 40%: terminal (large font, 18 pt) with the proof commands below ready in history, and Slack behind it.
- Record each act as its own take at 1080p or above. Record the voiceover separately if a take has dead air while the model thinks.

### Proof commands (have them in shell history)

```bash
gcloud compute instances get-iam-policy bastion-01 --zone us-central1-a --project antara-273-gke --format=json | grep -B2 -A2 persona-leo
gcloud storage buckets get-iam-policy gs://antara-273-gke-finance-reports --format=json | grep -B3 -A1 persona-zoe
gcloud storage buckets get-iam-policy gs://antara-273-gke-finance-reports --format=json | grep -B3 -A1 persona-quinn
kubectl -n northwind-apps get rolebindings
kubectl -n antara get pods -o wide -l app=agent -w
kubectl -n antara get scaledobjects
```

## Run of show

Voice notes for the pitch style: short sentences, one idea per scene, then stop talking and let the screen prove it. Name the problem before every demo. Never read the UI aloud. Pause one beat after each reveal. The "say" lines are written to be spoken; change words freely, but keep the claims exactly as written.

### Cold open · 0:00–0:40 · title card, then the empty chat as alice

> Every company runs three queues. A helpdesk queue. An access queue. A security queue.
> People wait in all three. Hours for an answer. Days for access. And nobody remembers to take access away.
> Companies would love an AI to run them. But they can't send their documents, their people or their permissions to someone else's AI.
> So we built one that never leaves the building. This is Antara.

### Act 1 · Ask · 0:40–2:20 · Prajval

| Time | Do | Say | Proves |
| --- | --- | --- | --- |
| 0:40 | As **alice**, ask *How do I get access to the production cluster?* | "Alice asks in plain English." | — |
| 1:00 | Open the sources; click a citation marker; open **AI guardrails** | "Every answer cites the company's own documents. Every check is code, not a prompt: access, grounding, secrets, network." | M1 (question runs as a Temporal workflow) |
| 1:25 | Switch to **bob** (contractor), ask a security-only question, e.g. *What are our open vulnerabilities?* | "Bob is a contractor. Same question, different person. Antara doesn't hide the answer after the fact. It never finds it, because permissions are applied inside the search." | RBAC on knowledge |
| 1:50 | Switch to **dave**, ask *Where is the signing key?* | "Even the CISO doesn't get a secret pasted into a chat." Point at `[redacted]` and the blue shield. | Guardrails |
| 2:05 | Hover **View trace** | "Every hop is traced: API, Temporal, agent, gateway, model. All inside our cluster." | M9 |

### Act 2 · Access that's actually real · 2:20–4:40 · Vinayak

| Time | Do | Say | Proves |
| --- | --- | --- | --- |
| 2:20 | As **leo**, in chat: *I need read access to the bastion for one hour to debug the build.* Pick **1 hour** on the duration chip | "Access requests are where helpdesks die. Leo just asks." | — |
| 2:45 | The live access card appears: two steps, **carol** then a security lead | "The bastion is high risk, so the chain is his manager, then security. Antara knew that from policy. The model didn't decide it." | Approval chain |
| 3:00 | Switch to **carol** → **Approvals**: read the card (reason in Leo's words, lease, SLA countdown), **Approve** | "Carol sees Leo's own reason, how long he wants it, and the clock." | M5 (approval signal to a waiting workflow) |
| 3:20 | Switch to **dave** → **Approve** | — | M1 |
| 3:30 | **Terminal**: run the `bastion-01` proof command. `persona-leo` is on the VM's IAM policy | "That's not a screenshot of our database. That's Google Cloud. Antara just put Leo's identity on a real VM's IAM policy, through a custom role that can do nothing else." | Real RBAC |
| 3:55 | As **leo** → **Access catalog** → the bastion card shows **You have access** and when it was last checked live | "And it checks the cloud, not its own memory." | — |
| 4:05 | Switch to **bob** → catalog, try to request the bastion | "Contractors can't ask for this at all, so there's nothing to approve by mistake." | — |
| 4:15 | As **leo** → **My requests**: the grant shows when it ends | "And in one hour it's gone. A durable timer takes it back, even if every worker restarts in between. We measured it to the second. You'll see it taken back in a few minutes." | M7, effectively-once (idempotency keys) |

Production database, buckets, Pub/Sub and the Kubernetes namespace work the same way. Do **not** use GitHub, Jira, Confluence, Jenkins, VPN, CRM, the AWS sandbox or `GCP project antara-prod` as proof: those 8 catalog entries are simulated.

### Act 3 · People move · 4:40–6:40 · Manoj

| Time | Do | Say | Proves |
| --- | --- | --- | --- |
| 4:40 | As **helen** (Head of People) → **People & roles** → org chart, find **Zoe Adams** | "Here's the part every company gets wrong. People move." | — |
| 4:55 | Zoe → **Move to a new role** → department **Finance**, manager **Fiona Clarke**, reason *Transferring to the analytics team* | "Zoe is moving from Engineering to Finance." | — |
| 5:10 | Stop on the preview: access that will be revoked (engineering artifacts, the Kubernetes namespace) and access she'll get (finance reports, analytics) | "Before anything happens, Antara shows exactly what she loses and what she gains. Nothing has happened yet." Pause. | — |
| 5:30 | Confirm. The lifecycle timeline ticks through its steps | "Now it happens. Each step is a durable workflow step: if a pod dies halfway, it picks up where it stopped." | M1, M7 |
| 5:50 | **Terminal**: finance bucket proof command shows `persona-zoe`. Optional: `kubectl -n northwind-apps get rolebindings` | "Real buckets. Real Kubernetes. Joiner, mover, leaver, and the cloud agrees." | Real RBAC |
| 6:05 | As **carol** → People & roles → **Leo** → **Change roles** → add **SRE** with a reason. The dialog shows the chain | "A role change is a promotion in permissions, so it goes through the manager line and a security lead. Only a security lead can make someone a security lead." | Approval chain |
| 6:25 | Show the bell (role change notice) and say SCIM | "And this directory doesn't have to be ours: Entra ID, Okta or Google Workspace can push people in over SCIM." | — |

Approve the role change off camera, or cut after the dialog. Onboarding and scheduled offboarding (a leaver runs at the end of their last day on a durable timer) work from the same menu; show them only if time allows.

### Act 4 · When something breaks, everyone knows · 6:40–8:10 · Manoj, then Prajval

| Time | Do | Say | Proves |
| --- | --- | --- | --- |
| 6:40 | As **alice**: *The VPN is down, I can't connect.* Then **leo** and **zoe** say the same in their own words | "Three people, three ways of saying it." | — |
| 7:00 | **Operations** as **erin**: one incident, three reporters | "One incident. Not three tickets. Reports are fanned in by the system they affect." | Fan-out/fan-in |
| 7:10 | **Slack `#ops`**: the incident card (header, facts, **Open in Antara**). Click the button | "And the on-call team hears about it where they already are." | Notifications |
| 7:25 | **Integrations** → **Preview gallery**: the same notice as a Teams card, an email and a text. **Delivery log**: the Slack row with its receipt | "Slack, Teams, email, SMS: one notice, rendered for each. Delivered by a notifier with two replicas, leases and retries, so a crash never sends it twice or not at all." (If Teams is connected, say "delivered" for Teams and show it. Email is always preview.) | M6, effectively-once |
| 7:45 | Operations: **Post update** on the incident, then **Resolve**. Switch to **alice**: her request shows the update | "Everyone who reported it is told. Nobody has to ask 'any news?'" | — |
| 7:55 | **Alerts** as **erin**: a SigNoz alert row with its timeline → **Acknowledge** | "Infrastructure alerts from SigNoz land in the same place, and page whoever is on call." | M9 |

### Act 5 · Talk to it from anywhere: MCP · 8:10–9:40 · Vinayak

| Time | Do | Say | Proves |
| --- | --- | --- | --- |
| 8:10 | Chat as **carol**: click **Connect via MCP** beside the message box. Show the endpoint and the one-line Claude Code command | "Every workflow you've seen is also a tool. Antara speaks the Model Context Protocol, so any AI assistant can use it, as you, with your permissions." | — |
| 8:25 | Terminal (connected as carol): `claude` → *What approvals are waiting for me?* then *Approve Leo's request, he needs it for the build.* (Create a fresh request from leo off camera first) | "Carol never opened Antara. Same approval, same audit trail." | M5 |
| 8:50 | Back in the browser as carol: the request shows Approved | — | — |
| 9:00 | Terminal (connected as dave): *Run a governance scan and show me any access drift.* | "Now the scary part. Someone gave access straight in the cloud console, behind everyone's back." | — |
| 9:15 | It finds Quinn (a Sales contractor) reading the finance reports bucket and Paul on the payments topic. *Remove Quinn's drift.* Rerun the `persona-quinn` proof command: empty | "Found it. Removed it. In the real cloud." | M8 (desired vs actual state) |
| 9:30 | Same terminal: *Leo is done debugging. Remove his bastion access.* Rerun the `bastion-01` proof command: empty | "And Leo's access from earlier: gone from the VM, without waiting for the hour. That's 48 tools: tickets, knowledge, incidents, alerts, approvals, access, people, governance and audit." | Real RBAC, effectively-once |

### Act 6 · One more thing · 9:40–11:30 · Ranadhir

> "One more thing. Everything you've just seen runs on a distributed system. So let's try to break it. Live."

| Time | Do | Say | Proves |
| --- | --- | --- | --- |
| 9:50 | As **alice** ask a new question. Immediately, Operations → **Terminate agent pod** → Run. Terminal shows the watch on agent pods | "I just killed the AI worker that was answering. The question doesn't care. It's a durable workflow, and another pod picks it up." | M7, M3 |
| 10:15 | **Model outage for 30 s** → Run, then ask a question | "The model goes down. Chat retries fast, background work retries patiently. She just waits a little." | M6, M4 |
| 10:35 | **Corrupt vector index** → Run. Event log shows the repair | "Someone corrupts the search index. The reconciler notices and rebuilds it on its own." | M8 |
| 10:50 | **Load test** → Run. Show the cluster map and `kubectl -n antara get scaledobjects` | "Now a flood. KEDA watches the queues and adds workers. When it's too much, we say 'try again in a moment', a 429, instead of falling over. Two API replicas share the load, and workers pull work, so no one is overwhelmed." | M2, M3, M4 |
| 11:10 | Operations → **Try any address** (type `api.openai.com`) | "And the promise from the start: inside the cluster, that's blocked in under a millisecond. Nothing leaves." | Sovereignty |
| 11:20 | SigNoz → Traces → one question end to end | "Every one of these failures is visible in one trace." | M9 |

GPU lane (M10): GKE has no GPU quota, so say it instead of running it: "Embedding work prefers a GPU lane and falls back to CPU after 20 seconds. Measured on our test cluster: a document ready in 22 seconds with the GPU lane gone." To show it live, run **Disable GPU lane**, upload a small `.md`, then **Restore GPU lane**, and rehearse first. Skip **Drain node 2** on GKE: it drains the first node in the list, which may be a model node.

### Close · 11:30–12:00 · Ranadhir, over a montage

Montage (2–3 s each): **maya**'s Home and Insights (business impact), **uma**'s Audit trail with **Export CSV**, **dave**'s Governance access review, the Architecture page.

> Antara. Your helpdesk, your access desk and your security team, in one assistant.
> It answers from your documents. It grants real access, and takes it back. It tells everyone when something breaks.
> It survives the failures we threw at it, and it never sends a byte to anyone else's AI.
> Try it yourself. The link is on screen.

End card: the link, the four names, "SJSU CMPE 273 · Group 5".

## The ten promises, where they show

| # | Mechanism | Scene |
| --- | --- | --- |
| 1 | Async messaging (Temporal task queues) | Act 1 trace, Act 2 chain, Act 3 lifecycle |
| 2 | Independent scaling (KEDA) | Act 6 load test |
| 3 | Load balancing (pull workers, two API replicas) | Act 6 pod kill, load test |
| 4 | Backpressure (429s) | Act 6 load test, model outage |
| 5 | Reliable messaging (approval signals) | Act 2 approvals, Act 5 MCP approval |
| 6 | Retries (fast chat, patient background) | Act 4 notifier, Act 6 model outage |
| 7 | Failure recovery (durable workflows) | Act 2 lease timer, Act 3 lifecycle, Act 6 pod kill |
| 8 | State reconciliation | Act 5 drift repair, Act 6 corrupt index |
| 9 | Distributed monitoring (OpenTelemetry, SigNoz) | Act 1 trace, Act 4 alerts, Act 6 SigNoz |
| 10 | Capability-aware scheduling (GPU lane, CPU fallback) | Act 6, spoken with the measured number |
| + | Effectively-once tool effects | Act 2 (idempotent grants), Act 4 (notifier) |
| + | Fan-out/fan-in | Act 4 incident dedup |
| + | Data lifecycle | Optional: delete a document in Documents; vectors, file and cached answers go with it |

## Words to use and to avoid

| Say | Never say |
| --- | --- |
| effectively-once | exactly-once |
| "rendered exactly as it will be delivered" (Teams/email in preview) | "we sent it to Teams/email" unless the Delivery log shows it |
| "real Google Cloud IAM / Kubernetes RBAC" for the 10 real connectors | "real" for GitHub, Jira, Confluence, Jenkins, VPN, CRM, AWS sandbox, GCP antara-prod |
| "the person switcher stands in for sign-in; production uses OIDC" | that the login is real |
| "embedding falls back from GPU to CPU (measured 22 s)" | that GKE has a GPU |
| numbers from [RESULTS.md](RESULTS.md) | market sizes or statistics without a source |

## If something goes wrong while recording

| Symptom | Do |
| --- | --- |
| An answer takes more than 20 s | Cut it in editing, or ask a question you warmed (cache answers in under 2 s). Don't speed up footage that shows a timer |
| The Slack card doesn't arrive | Integrations → Delivery log shows why; **Send test** to confirm; re-record Act 4 |
| Leo or Zoe already changed from a rehearsal | Reverse the move / revoke, or switch to another person in the same department (Leo ↔ Li, Zoe ↔ Noah) |
| The MCP client says 401 or disconnected | Re-copy the command from **Connect via MCP** as the right person and re-add it |
| The governance scan finds nothing | `scripts/plant-drift.sh up` again and rescan |

## After the last take

1. `scripts/plant-drift.sh down` if the drift was not removed on camera.
2. Move Zoe back to Engineering under Jun Park, and remove Leo's SRE role if it was approved.
3. `deploy/gke/power.sh stop` (about $1.20 an hour while running).
