from pathlib import Path

W, H = 1200, 830
out = []
INK, IND, MUTED = "#1E1B4B", "#4338CA", "#64748B"


def box(x, y, w, h, title, lines=(), fill="#EEF2FF", stroke=IND, dash=False, tsize=13.5):
    d = ' stroke-dasharray="5 4"' if dash else ""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="1.3"{d}/>')
    out.append(f'<text x="{x + 12}" y="{y + 21}" font-size="{tsize}" font-weight="700" fill="{INK}">{title}</text>')
    for i, line in enumerate(lines):
        out.append(f'<text x="{x + 12}" y="{y + 39 + i * 15}" font-size="11.2" fill="{MUTED}">{line}</text>')


def chip(x, y, w, label, fill="#FFFFFF"):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="24" rx="12" fill="{fill}" stroke="#A5B4FC"/>')
    out.append(f'<text x="{x + w / 2}" y="{y + 16}" font-size="11.5" text-anchor="middle" fill="{INK}" font-family="Menlo, monospace">{label}</text>')


def line(points, arrow=True, dash=False, color=IND, width=1.6):
    pts = " ".join(f"{x},{y}" for x, y in points)
    d = ' stroke-dasharray="6 4"' if dash else ""
    m = ' marker-end="url(#a)"' if arrow else ""
    out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{width}"{d}{m}/>')


def label(x, y, text, anchor="start", color=IND, size=11, weight=600):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" font-weight="{weight}">{text}</text>')


box(40, 18, 230, 62, "Employees &amp; operators", ["browser · persona-aware web app"], fill="#FFFFFF")
box(300, 18, 250, 62, "AI assistants (MCP clients)", ["Claude, any MCP client · opt-in"], fill="#FFFFFF", dash=True)
box(620, 18, 250, 62, "Google Cloud IAM", ["GCS · BigQuery · Compute · Pub/Sub"], fill="#FFFFFF")
box(900, 18, 260, 62, "Slack · Teams · email · webhook", ["incident cards, approvals, receipts"], fill="#FFFFFF")

out.append(f'<rect x="20" y="108" width="1160" height="560" rx="16" fill="#FBF8F1" stroke="{IND}" stroke-width="2"/>')
label(36, 130, "GKE regional cluster antara-273-gke · us-central1 · namespace antara · default-deny NetworkPolicy (Dataplane V2)", color=INK, size=12.5, weight=700)

box(40, 148, 200, 70, "Load balancer → Traefik", ["HTTPS (Let's Encrypt)", "retries on the other API copy"])
box(280, 148, 280, 70, "API ×2 (FastAPI)", ["auth · 429 admission gates · 202 + run id", "/mcp (48 tools) · SCIM 2.0 · web app"])

box(40, 252, 800, 98, "Temporal ×2 servers: durable workflows, timers, signals, retries", ["history in temporal-db (primary → standby)"], fill="#F5F3FF")
for i, q in enumerate(["agent", "tools", "ingest-cpu", "ingest-gpu", "reconciler"]):
    chip(56 + i * 128, 314, 116, q)
label(700, 331, "task queues", color=MUTED, weight=500)

workers = [
    ("agent", ["triage · RAG", "KEDA 1→N"]),
    ("ingest-cpu", ["extract · chunk", "embed · KEDA"]),
    ("ingest-gpu", ["GPU lane, 20 s", "→ CPU fallback"]),
    ("reconciler", ["repairs stuck docs,", "drift, every 30 s"]),
    ("tools", ["grants · leases", "JML · KEDA"]),
    ("notifier ×2", ["outbox · retries", "SKIP LOCKED"]),
]
for i, (name, lines) in enumerate(workers):
    x = 40 + i * 136
    box(x, 384, 126, 78, name, lines, fill="#ECFDF5", stroke="#0F766E", tsize=13)
    line([(x + 63, 384), (x + 63, 352)], color="#0F766E")
label(842, 372, "pull", color="#0F766E", anchor="end")

for x in (103, 239, 375, 511, 647):
    line([(x, 462), (x, 494)], arrow=False, color="#94A3B8")
line([(103, 494), (700, 494)], arrow=False, color="#94A3B8")
label(708, 498, "in-cluster only", color=MUTED, weight=500)
for x in (160, 410, 600):
    line([(x, 494), (x, 526)], color="#94A3B8")

box(40, 528, 250, 82, "Postgres + pgvector", ["documents, ACLs, vectors, approvals,", "audit · primary → WAL standby"], fill="#FFF7ED", stroke="#B45309")
box(310, 528, 200, 82, "Object store (S3)", ["SeaweedFS · originals, text", "primary → replica"], fill="#FFF7ED", stroke="#B45309")
box(530, 528, 150, 82, "Model gateway", ["concurrency caps · 429", "pinned model digests"], fill="#FFF7ED", stroke="#B45309")
box(700, 528, 160, 82, "Ollama ×2", ["qwen2.5:7b (chat)", "nomic-embed-text"], fill="#FFF7ED", stroke="#B45309")
line([(680, 569), (700, 569)], color="#B45309")

box(900, 148, 260, 62, "OpenTelemetry collectors ×2", ["one trace per question, every hop"], fill="#F0FDFA", stroke="#0F766E")
box(900, 222, 260, 76, "SigNoz (in-cluster)", ["traces · metrics · logs · alerts", "nothing shipped to a vendor"], fill="#F0FDFA", stroke="#0F766E")
box(900, 310, 260, 62, "Ops console · Temporal UI", ["chaos drills · operators only"], fill="#F0FDFA", stroke="#0F766E")
box(900, 384, 260, 78, "KEDA", ["scales agent, tools, ingest-cpu,", "ingest-gpu on queue backlog"], fill="#F0FDFA", stroke="#0F766E")
box(900, 476, 260, 134, "Egress (default deny)", ["only three explicit doors:", "• tools → Google APIs (private range)", "• notifier → channels (443, 587)", "• MCP is inbound; the client's", "  model sees what it reads"], fill="#FEF2F2", stroke="#B91C1C")

line([(150, 80), (150, 148)])
line([(425, 80), (425, 148)], dash=True)
line([(240, 183), (280, 183)])
line([(420, 218), (420, 252)])
label(428, 241, "start workflow, reply 202")
line([(560, 175), (900, 175)], dash=True, color="#0F766E")
label(730, 168, "spans, metrics, logs", anchor="middle", color="#0F766E")

line([(647, 462), (647, 478), (874, 478), (874, 96), (840, 96), (840, 82)], color="#B91C1C")
line([(846, 400), (888, 400), (888, 50), (900, 50)], color="#B91C1C")
label(866, 124, "IAM grants · revokes", anchor="end", color="#B91C1C")

box(40, 690, 545, 66, "Node pool default-pool", ["t2a-standard-4 (Arm), zones a + b, autoscales to 4 · app, Temporal, databases,", "SigNoz · persistent disks follow a pod to a new node"], fill="#FFFFFF", stroke="#94A3B8")
box(605, 690, 555, 66, "Node pool models", ["2 × c4a-standard-8 (Axion), zones b + c, tainted antara.dev/models ·", "one Ollama per node; the gateway sends each call to the less busy copy"], fill="#FFFFFF", stroke="#94A3B8")
label(600, 790, "Control plane managed by Google across three zones · images in Artifact Registry · every service runs at least two copies", anchor="middle", color=MUTED, weight=500, size=11.5)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">'
       f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
       f'<path d="M0,0 L10,5 L0,10 z" fill="context-stroke"/></marker></defs>'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>' + "".join(out) + "</svg>")
Path(__file__).with_name("arch.svg").write_text(svg)
print("ok")
