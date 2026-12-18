# Antara for the enterprise: MVP plan

Antara turns "can I get access to X?" into a routed, approved, time-boxed and audited grant on the real system, then takes it away again. The MVP shows it on a small company with real Google Cloud resources and a real Kubernetes cluster.

**Pitch line:** every grant is approved by the right person, applied to the real system in seconds, and removed when it is no longer needed. You can prove all three from the audit log.

## 1. The demo company: Northwind Ledger

Northwind Ledger is a 12-person fintech startup with four departments. Six of the people are the existing demo logins; six are new.

```
Maya (CEO)
├── Dave (CISO, security lead) ── Sam (service desk)
├── Ravi (VP Engineering)
│   └── Carol (Engineering manager)
│       ├── Alice (backend engineer)
│       ├── Erin (SRE, operator)
│       ├── Bob (contractor, frontend)
│       └── Leo (engineer, leaving)
└── Fiona (CFO)
    ├── Frank (finance analyst)
    └── Nina (finance analyst, joining)
```

| Persona | Title | Department | Groups | Job in the demo |
| --- | --- | --- | --- | --- |
| maya | CEO | Executive | employees, managers | Top of the org chart; approves Fiona's and Ravi's requests |
| dave | CISO | Security | employees, security-leads | Approves high-risk access and role changes |
| ravi | VP Engineering | Engineering | employees, managers | Carol's manager |
| carol | Engineering manager | Engineering | employees, managers | Approves her team's requests |
| alice | Backend engineer | Engineering | employees | Asks for access |
| erin | SRE | Engineering | employees, operators | Runs the operations console |
| bob | Frontend contractor | Engineering | contractors | Cannot self-request; shows the contractor limits |
| leo | Engineer | Engineering | employees | The leaver: all of his access is removed in one step |
| fiona | CFO | Finance | employees, managers | Approves finance requests |
| frank | Finance analyst | Finance | employees | Has birthright read access to finance data |
| nina | Finance analyst | Finance | employees | The joiner: birthright access arrives automatically |
| sam | Service desk agent | Security | employees, service-desk | Works tickets |

Each person is mapped to a cloud identity: a Google service account `persona-<id>@antara-273-gke.iam.gserviceaccount.com`. In a real company this would be their Google Workspace or Entra ID account. The mapping lives in the directory, so moving to real accounts means changing data, not code.

## 2. Real resources on Google Cloud

All resources are in project `antara-273-gke`, region `us-central1`. The total cost is about $0 a month within the free tier.

| Resource | Kind | Risk | Read gives | Write gives | Monthly cost |
| --- | --- | --- | --- | --- | --- |
| `gs://antara-273-gke-finance-reports` | File share | Medium | `storage.objectViewer` | `storage.objectAdmin` | ~$0 |
| `gs://antara-273-gke-eng-artifacts` | File share | Low (read pre-approved) | `storage.objectViewer` | `storage.objectAdmin` | ~$0 |
| BigQuery `finance_ledger` | Database | High | `bigquery.dataViewer` | `bigquery.dataEditor` | $0 |
| BigQuery `analytics_sandbox` | Database | Low (read pre-approved) | `bigquery.dataViewer` | `bigquery.dataEditor` | $0 |
| VM `build-runner-01` (e2-micro, no public IP, OS Login) | VM | Medium | `compute.osLogin` | `compute.osAdminLogin` (sudo) | $0 (free tier) |
| Pub/Sub `payments-events` | Messaging | Medium | `pubsub.subscriber` | `pubsub.publisher` | $0 |
| Kubernetes namespace `antara` (live already) | Kubernetes | Medium | ClusterRole `view` | ClusterRole `edit` | $0 |
| Optional: Cloud SQL Postgres `db-f1-micro` | Database | High | IAM database user | IAM database user | ~$10 (only if you approve it) |

**How Antara reaches Google Cloud, and why:**
- **One grantor service account** (`antara-grantor`). It can change IAM only on the resources above. It cannot create resources and has no project-wide roles.
- **A key in a Kubernetes Secret, mounted only into the tools pods.** Workload Identity is off on the cluster. Turning it on recreates the nodes, and the 32-vCPU quota (28 in use) cannot absorb the surge. Workload Identity is the follow-up (work item E7.3).
- **Egress stays closed.** The tools pods reach Google APIs only through `private.googleapis.com` (`199.36.153.8/30`), using pod host aliases. The NetworkPolicy allows that `/30` and nothing else.
- **Proof of access.** Antara asks Google directly, with `testIamPermissions` while acting as the persona. The UI shows "can read: yes/no" from Google, not from Antara's own database.

## 3. The workflows

### 3.1 Request access (built; now with real connectors)
1. Alice opens **Access catalog** and picks `finance_ledger`. The card shows "A security lead approves".
2. She chooses Read, writes a reason, and sends it.
3. The request is routed by risk. Dave gets a notification.
4. Dave approves from **Approvals**.
5. The tools worker adds Alice's cloud identity to the dataset's ACL. Alice gets a notification: "granted, ends in 3 minutes".
6. **Verify** on the grant shows the live check from Google: `bigquery.tables.getData`: yes.
7. The lease ends, the binding is removed, and **Verify** shows "no".

Every step is in the audit log.

### 3.2 Joiner (new)
1. Fiona adds Nina on **People** (name, title, department, manager).
2. The department's birthright policy grants the baseline at once, with no approval: Finance gets read access to `finance-reports` and `analytics_sandbox`.
3. Nina's first notification lists what she got and why.

### 3.3 Leaver (new; the pitch moment)
1. Dave or HR marks Leo as leaving.
2. One durable workflow disables Leo's login, then fans out a revoke to every live grant on every connector (GCS, BigQuery, VM, Kubernetes).
3. Each revoke retries on its own. The workflow survives pod restarts.
4. Dave gets a single report: "7 grants removed in 9 s, 0 left".

### 3.4 Mover (new)
Carol moves Alice from Engineering to Finance. Antara:
- grants Finance birthright access;
- opens an access review of her engineering-only grants for her new manager.

### 3.5 Access review (new)
- Dave starts a quarterly review.
- Each manager sees their reports' live grants and picks Keep or Revoke. Revoke takes effect at once.
- Grants nobody reviewed by the deadline are revoked automatically.
- The results go to the audit log and can be exported to CSV.

### 3.6 Drift repair (new; ties to promise 8, state reconciliation)
- The reconciler compares the real IAM bindings with Antara's live grants.
- A binding Antara made that has no live grant is removed.
- A binding someone added by hand is flagged on the Insights page.

## 4. Work items

Priority: P0 = needed for the pitch demo, P1 = strong enterprise signal, P2 = later. Each item is built test-first: a failing unit test on the in-memory fakes, then the service, then the adapter with its own test, then a live check on GKE.

### E1. Organization and identity
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E1.1 | Seed Northwind Ledger: 12 people, 4 departments, hierarchy, cloud principals | People page shows the tree from Maya down; every persona can sign in | P0 |
| E1.2 | Identity mapping: `cloud_principal` per person; connectors use it, never the login name | Unit test: a grant for alice targets `persona-alice@…` | P0 |
| E1.3 | Joiner: add a person on People; department birthright policy auto-grants | Adding Nina creates 2 grants with `decided_by = policy` | P0 |
| E1.4 | Leaver: one workflow revokes every live grant on every connector, disables login | Live: Leo's 4 real bindings are gone and he gets 403 | P0 |
| E1.5 | Mover: department change triggers birthright plus a review of old grants | Alice moved: finance grants appear, an engineering review opens | P1 |

### E2. Real resource connectors
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E2.1 | Connector registry (Strategy + Factory): `AccessConnector` port, one adapter per kind, built from settings | Adding a connector touches no service code | P0 |
| E2.2 | GCP IAM connectors: GCS bucket, BigQuery dataset, Compute instance, Pub/Sub topic. Read-modify-write on the policy with its etag; retry on conflict | Adapter tests on a mock Google API; live grant and revoke on each resource | P0 |
| E2.3 | `scripts/gcp-resources.sh up\|down\|status`: creates the resources, persona accounts and grantor, idempotently | Re-running changes nothing; `down` removes everything it made | P0 |
| E2.4 | Verify access: `testIamPermissions` as the persona, shown on the grant | Yes during the lease, no after | P0 |
| E2.5 | Drift repair in the reconciler: orphaned bindings removed, manual ones flagged | Delete a grant row: the binding is gone within one sweep | P1 |
| E2.6 | Cloud SQL connector (IAM database user) | Only if the ~$10 a month is approved | P2 |

### E3. Requests and approvals
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E3.1 | Eligibility: department-scoped resources (Finance data is requestable by Finance and managers only) | Alice gets "not eligible", with the reason | P1 |
| E3.2 | Two-step approval for high risk: manager, then security lead (Chain of Responsibility) | Payroll needs Carol, then Dave; each is notified in turn | P1 |
| E3.3 | Request timeline on My requests: requested, routed, decided, provisioned, verified, expires, revoked | Each step has a time and an actor | P0 |
| E3.4 | Delegation while away | Carol delegates to Ravi for 3 days | P2 |

### E4. Governance
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E4.1 | Access review campaigns, with auto-revoke at the deadline | Live: an unreviewed grant is removed when the review closes | P1 |
| E4.2 | Separation-of-duties rules checked at request time (Specification pattern) | Write on `finance_ledger` plus publish on `payments-events` is refused | P1 |
| E4.3 | Audit explorer with filters and CSV export | Export opens in a spreadsheet | P1 |

### E5. Insights
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E5.1 | Access risk view: who holds what, privileged grants, drift, upcoming expiries | Numbers match the live IAM policy | P1 |

### E6. Agentic assistant
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E6.1 | Chat tool "what can I access?" and "what can Alice access?" (managers only) | Answer comes from live grants, never from the model | P1 |
| E6.2 | Proactive monitor: suggests revoking unused or risky grants; acts only after a person confirms | A recommendation card with Revoke and Keep | P2 |

### E7. Enterprise platform
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E7.1 | Directory sync from LDAP / Active Directory (in-cluster stand-in), SCIM-style | A user added in LDAP appears within one sync | P2 |
| E7.2 | SSO through Entra ID or Google Workspace (the OIDC mode exists) | Log in with a real account | P2 |
| E7.3 | Workload Identity instead of the grantor key | No key in the cluster | P2 |

### E8. Business impact (the VC view)
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E8.1 | Impact page: deflection rate, hours saved, cost per ticket, time to access, MTTR, adoption; each number shows how it is computed | Every tile opens its formula and source rows | P0 |
| E8.2 | 90 days of realistic synthetic history for Northwind, clearly marked as synthetic and removable in one command | Charts show weekly seasonality; `synthetic_rows` reports what was added | P0 |

### E9. Persona homes (one screen per job)
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E9.1 | One Home page that changes by persona: employee, manager, security lead, service desk, SRE, executive, people ops, auditor. Panes ordered by "what do I act on now", then "how are we doing", then "what changed" | Each persona sees at most 6 panes and no empty ones | P0 |
| E9.2 | Role switcher for people with several roles (Dave is a security lead and a manager) | Switching changes the panes, not the URL | P0 |
| E9.3 | Navigation cut to Home, Ask, Access, People, Insights, Admin | No page is reachable from two menu items | P1 |

### E10. Notification channels
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E10.1 | Transactional outbox and two competing dispatcher replicas (`SKIP LOCKED` plus a lease), with backoff and a dead letter | Integration test: two consumers, no duplicate sends | P0 |
| E10.2 | Slack (webhook plus bot DM), Teams (Workflows webhook with Adaptive Cards), email (SMTP), signed webhook | Adapter tests on mock APIs; one secret turns each one on | P0 |
| E10.3 | Preview sink and Integrations page with setup steps, test send, delivery log; per-user preferences with mandatory kinds locked | The demo shows the exact Slack and Teams cards without accounts | P0 |

### E11. People operations and assistant tools
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E11.1 | People admin: add, edit, move, offboard; RBAC through people-ops, security leads and managers | An offboarded person loses every real grant in one workflow | P0 |
| E11.2 | Chat tools that ask for missing details before acting: look up a person, my access, who approves, request access, change a role, add or offboard a person | Each tool asks a clarifying question when a required detail is missing; the action needs a confirmation | P1 |
| E11.3 | MCP endpoint exposing the same operations with the caller's identity and RBAC | Claude Desktop lists and calls the tools as a signed-in user | P1 |

### E12. Describe it, get it (lessons from Vezel)
| ID | Item | Acceptance | Priority |
| --- | --- | --- | --- |
| E12.1 | Ask for a view: "pending approvals by risk for my team this month" becomes a chart pane. The model only picks from a governed metric catalog (metric, breakdown, period, chart). The server builds the query from fixed fragments, never from model text | An eval set of 30 phrasings maps to the right spec; a bad spec falls back to a keyword match or a clear "I can show…" list | P0 |
| E12.2 | Views inherit the viewer's RBAC: a manager's "my team" is their reports, an executive sees the company, an employee sees only their own | The same view saved by Carol and opened by Alice shows only Alice's rows | P0 |
| E12.3 | Pin a view to Home; share it with a group after an owner approves publishing (draft, published, retired) | Ravi publishes "Engineering access load" to managers; it appears on their Home | P1 |
| E12.4 | Describe a policy: "new finance analysts get finance-reports read and the ledger read for 30 days" drafts a birthright rule as a reviewable diff; a security lead approves before it applies | The draft names only catalog resources; nothing applies until approved | P1 |
| E12.5 | Embeddable "Ask IT" widget (one script tag) for an intranet or another SaaS product, signed in with the host's identity | Works inside a plain HTML page | P2 |
| E12.6 | Trust page with live evidence: egress policies, pinned model digests, retention, audit chain, "no data leaves the network" | Each claim links to the setting or log that proves it | P1 |

## 5. What we take from Vezel, and what we leave

Vezel ("Adaptive SaaS") is an embedded builder: a SaaS vendor's customers describe dashboards, forms, workflows and assistants in plain English, and the generated extension runs inside the vendor's app with the vendor's permissions. It sells to SaaS product teams, not to IT, so it is a pattern to borrow rather than a competitor.

| Vezel idea | Antara version | Item |
| --- | --- | --- |
| Describe a dashboard in plain English | Ask for a view over a governed metric catalog; the model picks fields, the server writes the query | E12.1 |
| Extensions inherit the host's auth and RBAC | Views and policies run with the viewer's scope, never wider | E12.2 |
| Central control plane: publishing, permissions, approvals, lifecycle | Draft, publish with approval, retire, for views and policies | E12.3, E12.4 |
| Workflows and forms from a description | Birthright and request policies drafted from a sentence, reviewed as a diff | E12.4 |
| White-labeled, embedded in the host product | One-tag "Ask IT" widget | E12.5 |
| Zero training, tenant isolation, ephemeral processing | Stronger: the model and data never leave the cluster; the Trust page shows the evidence | E12.6 |

What we leave out:
- **Free-form generated code or SQL.** A 1.5B to 7B local model writing SQL is a safety and correctness risk. Antara constrains the model to choices from a catalog, as AGENTS.md requires.
- **Unsourced headline numbers.** Vezel's "2x" and "40%" have no definition. Every Antara metric shows its formula and source rows (E8.1).

## 5a. Request policy (fixed 2026-12-07 after review)

Before this fix every person could ask for every resource; approval was the only gate. A service desk agent could ask for the finance ledger or the production cluster, and their IT manager would approve it. Leaders (Lumos, ConductorOne, Okta Identity Governance) separate three questions, and Antara now does too:

| Question | Antara rule |
| --- | --- |
| Who may even ask? | `read_audience` and `write_audience` on each resource: everyone, a department or a group. The catalog shows only what you may ask for; anything else is refused before an approval opens, naming who it is for and the owner to ask. |
| Who approves? | Policy for low-risk reads, a security lead for high risk, otherwise the requester's manager. Next: manager then owner (E3.2). |
| Who owns it? | A named owner (`owner_id`) and an admin group (security leads or operators), never "any manager". |

The service desk files requests for people and can see what a person holds in order to help. It never holds, approves or removes that access.

## 5b. UI parity targets (top-tier products, aim for 80%)

| Surface | Reference products | What they do that we must match |
| --- | --- | --- |
| Org chart | ChartHop, Pingboard, Rippling, Lattice | Horizontal tree with pan, zoom and fit; cards with avatar, name, title, department color and a "+N reports" badge; expand and collapse per node; hover card with role, manager, team size and roles; click opens a profile side panel; search that zooms to a person and highlights the chain up to the CEO; "my team" and "whole company"; color by department |
| Access overlay on the org chart | Lumos, ConductorOne | Pick a resource and the people who hold it light up on the chart, by role (read or write), with expiry. This is the pitch moment where org and access meet. |
| Person profile | Rippling, Okta | Tabs for overview, access (live grants with Verify, Remove, Change role and a Console link), requests, and history (audit) |
| Resource page | Lumos app page, ConductorOne | Owner, risk, who may ask, who approves, holders, a live Google check, a Console link |
| Access catalog | Lumos AppStore | Only requestable items, "for you" first, the approval path before you ask, one-click request with a reason |

## 6. Build order for the pitch

1. E2.3: create the cloud resources and identities.
2. E1.1, E1.2: the company and its identity mapping.
3. E2.1, E2.2, E2.4: real grants and the Verify button.
4. E1.4, E1.3: leaver and joiner.
5. E3.3: request timeline.
6. E4.1, E2.5: reviews and drift repair.

## 7. How it is built

| Concern | Approach |
| --- | --- |
| Layers | Ports in `<slice>/ports.py`, rules in `services.py`, I/O in adapters, thin entry points (AGENTS.md) |
| Tests | Red, green, refactor. Services at 100% line coverage on fakes; adapters against real Postgres or a mock cloud API; every workflow on Temporal's time-skipping server; a live check on GKE before calling it done |
| Strategy + Factory | One `AccessConnector` per kind, chosen by the resource's `connector` field |
| Specification | Eligibility, birthright and separation-of-duties rules are small composable predicates |
| Chain of Responsibility | Approval steps: policy, then manager, then security lead |
| Saga | The leaver fans out revokes; each step is idempotent and retried, so there is nothing to compensate |
| Optimistic concurrency | IAM policy updates carry the etag; on conflict, re-read and retry |
| Effectively-once | Deterministic binding names and idempotency keys, so a retried grant or revoke changes nothing twice |

## 8. Five-minute pitch demo

1. **Org chart** (People): "Northwind Ledger, 12 people, four departments."
2. **Request, live:**
   - Alice asks for `finance_ledger` read. Dave approves on his phone (notification).
   - Verify shows Google saying "yes".
   - Show the binding in the Cloud Console.
3. **Policy speed:** Alice asks for `analytics_sandbox` read. It is granted in under 2 seconds, with nobody involved.
4. **Leaver:** Leo leaves. Seven grants across GCS, BigQuery, the VM and Kubernetes go in one click; Verify shows "no" on each.
5. **Insights:** approvals per day, time to decision, live grants by risk, zero drift.
