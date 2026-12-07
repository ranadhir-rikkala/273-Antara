import {
  ActivityIcon, BotIcon, CpuIcon, ExternalLinkIcon, FileStackIcon, GaugeIcon, GlobeIcon, HardDriveIcon, RefreshCwIcon, RouteIcon,
  ShieldCheckIcon, WrenchIcon, type LucideIcon,
} from "lucide-react";
import { useState } from "react";
import { Page } from "@/components/page";
import { LOGOS, type LogoName } from "@/lib/logos";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

type Glyph = LogoName | LucideIcon;
type Tile = { id: string; name: string; note: string; glyph: Glyph; pods?: string; standby?: boolean };
type Proof = { label: string; href: string; inApp?: boolean };
type Mechanism = { key: string; number?: number; title: string; how: string; tiles: string[]; proof: Proof };

const INK: LogoName[] = ["temporal", "ollama", "openTelemetry", "letsEncrypt", "helm"];

function Mark({ glyph, className }: { glyph: Glyph; className?: string }) {
  if (typeof glyph !== "string") {
    const Icon = glyph;
    return <Icon className={cn("size-5 shrink-0", className)} aria-hidden />;
  }
  const logo = LOGOS[glyph];
  return (
    <svg viewBox="0 0 24 24" aria-hidden className={cn("size-5 shrink-0", className)} fill={INK.includes(glyph) ? "currentColor" : logo.hex}>
      <path d={logo.path} />
    </svg>
  );
}

const SERVER: Tile[] = [
  { id: "control", name: "k3s control plane", note: "API server and scheduler", glyph: "kubernetes" },
  { id: "keda", name: "KEDA", note: "Scales workers on queue backlog", glyph: GaugeIcon },
  { id: "appdb", name: "Postgres primary", note: "app-db with pgvector", glyph: "postgres" },
  { id: "tdb", name: "Temporal database primary", note: "temporal-db", glyph: "postgres" },
  { id: "s3", name: "SeaweedFS primary", note: "Uploaded files over the S3 API", glyph: HardDriveIcon },
  { id: "signoz", name: "SigNoz", note: "ClickHouse, ZooKeeper and a collector", glyph: ActivityIcon },
  { id: "ollama1", name: "ollama-1", note: "Standby model copy, takes over on failure", glyph: "ollama", standby: true },
];

const WORKER: Tile[] = [
  { id: "ollama0", name: "ollama-0", note: "qwen2.5:7b, 6 chat and 2 embedding threads", glyph: "ollama" },
  { id: "ollamab", name: "ollama-b", note: "qwen2.5:7b, 6 chat and 2 embedding threads", glyph: "ollama" },
  { id: "appdb2", name: "Postgres standby", note: "app-db, streaming replica", glyph: "postgres", standby: true },
  { id: "tdb2", name: "Temporal database standby", note: "temporal-db, streaming replica", glyph: "postgres", standby: true },
  { id: "s3b", name: "SeaweedFS replica", note: "Second copy of every file", glyph: HardDriveIcon, standby: true },
];

const BOTH: Tile[] = [
  { id: "api", name: "API", note: "Admits a request or answers 429", glyph: "fastapi", pods: "2" },
  { id: "temporal", name: "Temporal", note: "Two clustered servers hold the task queues", glyph: "temporal", pods: "2" },
  { id: "agent", name: "Agent worker", note: "Answers questions, KEDA on chat backlog", glyph: BotIcon, pods: "2–4" },
  { id: "tools", name: "Tools worker", note: "Runs approved actions effectively-once", glyph: WrenchIcon, pods: "2–3" },
  { id: "ingestcpu", name: "Ingest, CPU lane", note: "Chunks and embeds documents", glyph: FileStackIcon, pods: "2–4" },
  { id: "ingestgpu", name: "Ingest, GPU lane", note: "Runs on CPU here, falls back after 20 s", glyph: CpuIcon, pods: "2" },
  { id: "gateway", name: "Model gateway", note: "429 when busy, balances the two copies", glyph: RouteIcon, pods: "2" },
  { id: "reconciler", name: "Reconciler", note: "Repairs stuck or corrupted documents", glyph: RefreshCwIcon, pods: "2" },
  { id: "otel", name: "OTel collector", note: "Traces and metrics into SigNoz", glyph: "openTelemetry", pods: "2" },
  { id: "temporalui", name: "Temporal UI", note: "Workflow histories for operators", glyph: "temporal", pods: "2" },
];

const TEMPORAL_UI: Proof = { label: "Open Temporal UI", href: "/temporal" };
const OPS: Proof = { label: "Open the operations dashboard", href: "/ops" };
const KUBE: Proof = { label: "Open the Kubernetes dashboard", href: "/ops/kubernetes" };
const TRACES: Proof = { label: "Open SigNoz traces", href: "/signoz" };

const MECHANISMS: Mechanism[] = [
  { key: "async", number: 1, title: "Async messaging", how: "The API never calls a worker. It starts a workflow and Temporal hands each step to whichever worker pulls it from its task queue.", tiles: ["api", "temporal", "tdb", "agent", "tools", "ingestcpu", "ingestgpu"], proof: TEMPORAL_UI },
  { key: "scaling", number: 2, title: "Independent scaling", how: "KEDA reads each queue's backlog and scales that worker alone: agent 2 to 4 pods, ingest 2 to 4, tools 2 to 3.", tiles: ["keda", "control", "temporal", "agent", "tools", "ingestcpu"], proof: KUBE },
  { key: "balancing", number: 3, title: "Load balancing", how: "Workers pull work, so a busy pod simply takes less. Two API replicas share traffic, and the gateway sends each call to the less busy model copy.", tiles: ["api", "agent", "tools", "ingestcpu", "gateway", "ollama0", "ollamab"], proof: OPS },
  { key: "backpressure", number: 4, title: "Backpressure", how: "When too much is in flight the API answers 429 before starting work, and the gateway answers 429 when every model slot is taken.", tiles: ["api", "gateway", "ollama0", "ollamab"], proof: OPS },
  { key: "reliable", number: 5, title: "Reliable messaging", how: "A manager's approval is a Temporal signal stored in the database. It waits there if every worker is down and is delivered when one returns.", tiles: ["temporal", "tdb", "tdb2", "tools", "agent"], proof: TEMPORAL_UI },
  { key: "retries", number: 6, title: "Retries", how: "Chat retries fast with a short budget so people are not left waiting. Embedding retries patiently for minutes, because nobody is watching it.", tiles: ["temporal", "agent", "ingestcpu", "ingestgpu", "gateway"], proof: TEMPORAL_UI },
  { key: "recovery", number: 7, title: "Failure recovery", how: "Every completed step is recorded. Kill a worker mid-request and another pod replays the history and carries on from the last step.", tiles: ["temporal", "tdb", "agent", "tools", "ingestcpu"], proof: TEMPORAL_UI },
  { key: "reconcile", number: 8, title: "State reconciliation", how: "The reconciler compares documents, vectors and files on a schedule and repairs anything stuck or corrupted, in about 30 seconds.", tiles: ["reconciler", "appdb", "s3"], proof: OPS },
  { key: "monitoring", number: 9, title: "Distributed monitoring", how: "Every service emits OpenTelemetry. The collectors forward it to SigNoz, so one trace follows a request across pods and machines.", tiles: ["otel", "signoz", "api", "agent", "tools", "gateway"], proof: TRACES },
  { key: "capability", number: 10, title: "Capability-aware scheduling", how: "Documents go to the GPU lane first. If no GPU worker starts them within 20 seconds, the CPU lane takes over. Here the GPU lane runs on CPU, but the routing and fallback are real.", tiles: ["ingestgpu", "ingestcpu", "temporal"], proof: OPS },
  { key: "once", title: "Effectively-once tool effects", how: "Each action carries an idempotency key in a ledger, so a retried step never files the same ticket twice.", tiles: ["tools", "appdb"], proof: TEMPORAL_UI },
  { key: "fanout", title: "Fan-out, fan-in", how: "Outage reports from many people fan in to one incident per affected system, so the desk sees one problem instead of a storm of tickets.", tiles: ["agent", "tools", "appdb"], proof: { label: "Open the operations console", href: "#operations", inApp: true } },
  { key: "lifecycle", title: "Data lifecycle", how: "Deleting a document purges its vectors, its file and every cached answer that cited it.", tiles: ["api", "appdb", "s3"], proof: OPS },
];

const PATH: { glyph: Glyph; name: string; note: string }[] = [
  { glyph: GlobeIcon, name: "Browser", note: "HTTPS only" },
  { glyph: "traefik", name: "Traefik", note: "Let's Encrypt certificate" },
  { glyph: "fastapi", name: "API ×2", note: "Admission, 429 when full" },
  { glyph: "temporal", name: "Temporal", note: "Durable task queues" },
  { glyph: BotIcon, name: "Workers", note: "Agent, tools, ingest" },
  { glyph: RouteIcon, name: "Gateway ×2", note: "429 when busy" },
  { glyph: "ollama", name: "Ollama", note: "Two copies, balanced" },
];

const DASHBOARDS: { glyph: Glyph; title: string; what: string; proof: Proof }[] = [
  { glyph: ActivityIcon, title: "Antara operations", what: "Queue backlog, documents processing, 429s and latency per service", proof: OPS },
  { glyph: "kubernetes", title: "Antara Kubernetes", what: "Pods per node, KEDA replica counts, CPU and memory", proof: KUBE },
  { glyph: "openTelemetry", title: "SigNoz traces", what: "One trace per request across API, workers and gateway", proof: TRACES },
  { glyph: "temporal", title: "Temporal UI", what: "Every workflow with its history, retries and signals", proof: TEMPORAL_UI },
];

const STACK: LogoName[] = ["googleCloud", "kubernetes", "traefik", "letsEncrypt", "fastapi", "python", "react", "temporal", "postgres", "ollama", "qwen", "openTelemetry", "clickhouse", "helm", "docker"];

function TileView({ tile, lit }: { tile: Tile; lit: boolean | null }) {
  return (
    <li
      data-lit={lit === true || undefined}
      className={cn(
        "bg-background relative flex items-start gap-3 rounded-xl border px-3 py-2.5 transition-[opacity,box-shadow,border-color] duration-300",
        tile.standby && "border-waiting/50 border-dashed",
        lit === false && "opacity-35",
        lit === true && "border-signal ring-signal/25 ring-3",
      )}
    >
      <Mark glyph={tile.glyph} className={cn("mt-0.5", typeof tile.glyph !== "string" && (tile.standby ? "text-waiting" : "text-foreground"))} />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-2">
          <span className="truncate text-sm font-medium">{tile.name}</span>
          {tile.pods && <span className="text-muted-foreground shrink-0 text-xs tabular-nums">{tile.pods.includes("–") ? `${tile.pods} pods` : `×${tile.pods}`}</span>}
          {tile.standby && <span className="text-waiting shrink-0 text-xs">standby</span>}
        </div>
        <p className="text-muted-foreground text-xs leading-snug">{tile.note}</p>
      </div>
    </li>
  );
}

function Machine({ name, machine, detail, tiles, lit }: { name: string; machine: string; detail: string; tiles: Tile[]; lit: (id: string) => boolean | null }) {
  return (
    <section aria-label={name} className="bg-card flex flex-col gap-4 rounded-2xl border p-4 md:p-5">
      <header>
        <h3 className="font-wordmark text-lg font-[600] tracking-wide">{name}</h3>
        <p className="text-sm">{machine}</p>
        <p className="text-muted-foreground text-xs">{detail}</p>
      </header>
      <ul className="grid gap-2 sm:grid-cols-2">
        {tiles.map((tile) => <TileView key={tile.id} tile={tile} lit={lit(tile.id)} />)}
      </ul>
    </section>
  );
}

function ProofLink({ proof, className }: { proof: Proof; className?: string }) {
  return (
    <a
      href={proof.href}
      target={proof.inApp ? undefined : "_blank"}
      rel={proof.inApp ? undefined : "noopener"}
      className={cn("text-signal inline-flex items-center gap-1.5 text-sm font-medium underline-offset-4 hover:underline", className)}
    >
      {proof.label}
      {!proof.inApp && <ExternalLinkIcon className="size-3.5" aria-hidden />}
    </a>
  );
}

export function ArchitecturePage() {
  const { config, has } = useSession();
  const [picked, setPicked] = useState<Mechanism | null>(null);
  const lit = (id: string) => (picked ? picked.tiles.includes(id) : null);
  const proofFor = (proof: Proof): Proof =>
    proof.href === "/temporal" ? { ...proof, href: config?.temporal_url || "/temporal" } : proof.href === "/signoz" ? { ...proof, href: config?.signoz_url || "/signoz" } : proof;

  return (
    <Page className="max-w-6xl">
      <header className="mb-8 flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
        <div className="max-w-2xl">
          <h1 className="font-wordmark text-[clamp(1.7rem,4vw,2.4rem)] leading-tight font-[700] tracking-wide">Architecture</h1>
          <p className="text-muted-foreground mt-2 text-[0.95rem] leading-relaxed">
            Two Google Cloud Compute Engine VMs in us-central1 form one k3s cluster. Every stateless service runs twice, one pod on each machine, and the
            databases and object store stream to a standby on the other machine.
          </p>
        </div>
        <div className="flex flex-col items-start gap-1 text-sm md:items-end">
          <span className="inline-flex items-center gap-2">
            <Mark glyph="qwen" className="size-4" />
            <span className="font-medium">{config?.model || "qwen2.5:7b"}</span>
            <span className="text-muted-foreground">answers</span>
          </span>
          <span className="text-muted-foreground">nomic-embed-text embeds, 768 dimensions</span>
        </div>
      </header>

      <section aria-labelledby="path-title" className="mb-10">
        <h2 id="path-title" className="mb-4 text-base font-semibold">How a question travels</h2>
        <ol className="flex flex-col gap-0 md:flex-row">
          {PATH.map((step, index) => (
            <li key={step.name} className="relative flex flex-1 items-start gap-3 pb-5 md:flex-col md:items-center md:gap-2 md:pb-0 md:text-center">
              {index < PATH.length - 1 && <span aria-hidden className="bg-signal absolute top-9 bottom-0 left-[1.0625rem] w-0.5 md:top-[1.0625rem] md:bottom-auto md:left-1/2 md:h-0.5 md:w-full" />}
              <span className="bg-background border-signal/60 relative z-10 grid size-9 shrink-0 place-items-center rounded-full border-2">
                <Mark glyph={step.glyph} className={cn("size-4.5", typeof step.glyph !== "string" && "text-foreground")} />
              </span>
              <span className="pt-1 md:pt-0">
                <span className="block text-sm font-medium">{step.name}</span>
                <span className="text-muted-foreground block text-xs">{step.note}</span>
              </span>
            </li>
          ))}
        </ol>
        <div className="text-muted-foreground mt-5 flex flex-col gap-1.5 text-sm md:flex-row md:justify-between md:gap-6">
          <p className="inline-flex items-start gap-2">
            <Mark glyph="postgres" className="mt-0.5 size-4" />
            <span>Postgres with pgvector keeps chunks, tickets and the answer cache. SeaweedFS keeps the uploaded files.</span>
          </p>
          <p className="text-waiting shrink-0">If both copies fail, the gateway fails over to ollama-1.</p>
        </div>
      </section>

      <section aria-labelledby="mech-title" className="mb-6">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="mech-title" className="text-base font-semibold">The ten mechanisms</h2>
          <p className="text-muted-foreground text-sm">Pick one to light up the services that carry it.</p>
        </div>
        <div role="group" aria-label="Mechanisms" className="flex flex-wrap gap-1.5">
          {MECHANISMS.map((item) => {
            const on = picked?.key === item.key;
            return (
              <button
                key={item.key}
                type="button"
                aria-pressed={on}
                onClick={() => setPicked(on ? null : item)}
                className={cn(
                  "inline-flex h-8 items-center gap-2 rounded-full border px-3 text-sm transition-colors",
                  item.number ? "" : "border-dashed",
                  on ? "border-signal bg-signal/12 text-foreground" : "bg-background hover:bg-accent",
                )}
              >
                {item.number && <span className="font-wordmark text-signal text-xs tabular-nums">{item.number}</span>}
                {item.title}
              </button>
            );
          })}
        </div>
        <div aria-live="polite" className="mt-4 min-h-[4.5rem] border-l-2 pl-4" style={{ borderColor: picked ? "var(--signal)" : "var(--border)" }}>
          {picked ? (
            <>
              <p className="text-sm font-semibold">
                {picked.number ? `${picked.number}. ` : "Bonus: "}
                {picked.title}
              </p>
              <p className="text-muted-foreground mt-1 max-w-3xl text-sm leading-relaxed">{picked.how}</p>
              <ProofLink proof={proofFor(picked.proof)} className="mt-1.5" />
            </>
          ) : (
            <p className="text-muted-foreground max-w-3xl pt-1 text-sm leading-relaxed">
              These are the ten promises the project was approved on, plus three bonus ones with dashed borders. Each one names the services involved and
              the dashboard that proves it live.
            </p>
          )}
        </div>
      </section>

      <section aria-labelledby="cluster-title" className="mb-12 rounded-3xl border border-dashed p-3 md:p-4">
        <header className="mb-3 flex flex-wrap items-center gap-x-5 gap-y-1 px-1">
          <h2 id="cluster-title" className="sr-only">The cluster</h2>
          <span className="inline-flex items-center gap-2 text-sm font-medium">
            <Mark glyph="googleCloud" className="size-4" />
            Google Cloud, us-central1
          </span>
          <span className="inline-flex items-center gap-2 text-sm font-medium">
            <Mark glyph="kubernetes" className="size-4" />
            k3s cluster on two VMs
          </span>
          <span className="text-muted-foreground inline-flex items-center gap-2 text-sm">
            <ShieldCheckIcon className="text-signal size-4" aria-hidden />
            No traffic leaves the network
          </span>
        </header>
        <div className="grid gap-3 lg:grid-cols-2">
          <Machine name="antara-server" machine="t2a-standard-4, 4 vCPU Ampere ARM, 16 GB" detail="Node 1. Control plane, database primaries and the standby model copy." tiles={SERVER} lit={lit} />
          <Machine
            name="antara-worker"
            machine="c4a-standard-16, 16 vCPU Axion ARM, 64 GB"
            detail="Node 2. Tainted workers-only, so only pods that opt in run here. Two serving model copies and the standbys."
            tiles={WORKER}
            lit={lit}
          />
        </div>
        <section aria-labelledby="both-title" className="bg-card mt-3 rounded-2xl border p-4 md:p-5">
          <header className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
            <h3 id="both-title" className="font-wordmark text-lg font-[600] tracking-wide">On both nodes</h3>
            <p className="text-muted-foreground text-xs">One pod on each machine, active and active. KEDA adds pods to the workers when their queue backs up.</p>
          </header>
          <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
            {BOTH.map((tile) => <TileView key={tile.id} tile={tile} lit={lit(tile.id)} />)}
          </ul>
        </section>
        <p className="text-muted-foreground mt-3 flex flex-wrap gap-x-5 gap-y-1 px-1 text-xs">
          <span className="inline-flex items-center gap-1.5"><i aria-hidden className="bg-background inline-block size-3 rounded border" /> serving</span>
          <span className="inline-flex items-center gap-1.5"><i aria-hidden className="border-waiting bg-background inline-block size-3 rounded border border-dashed" /> standby, takes over on failure</span>
          <span>Both models are pinned by digest. A network policy blocks egress, and the boundary check in the console proves it.</span>
        </p>
      </section>

      <section aria-labelledby="dash-title" className="mb-12">
        <h2 id="dash-title" className="mb-1 text-base font-semibold">See it live</h2>
        <p className="text-muted-foreground mb-4 text-sm">Each dashboard opens in a new tab and reads from the running cluster.</p>
        <ul className="divide-y border-y">
          {DASHBOARDS.map((board) => {
            const proof = proofFor(board.proof);
            return (
              <li key={board.title}>
                <a href={proof.href} target="_blank" rel="noopener" className="group hover:bg-card flex items-center gap-4 px-2 py-4 transition-colors">
                  <span className="bg-card group-hover:bg-background grid size-11 shrink-0 place-items-center rounded-xl border">
                    <Mark glyph={board.glyph} className={cn("size-6", typeof board.glyph !== "string" && "text-signal")} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium">{board.title}</span>
                    <span className="text-muted-foreground block text-sm">{board.what}</span>
                  </span>
                  <span className="text-muted-foreground hidden text-xs sm:block">{proof.href}</span>
                  <ExternalLinkIcon className="text-muted-foreground group-hover:text-foreground size-4 shrink-0" aria-hidden />
                </a>
              </li>
            );
          })}
          <li>
            {has("operators") ? (
              <a href="#operations" className="group hover:bg-card flex items-center gap-4 px-2 py-4 transition-colors">
                <span className="bg-card group-hover:bg-background grid size-11 shrink-0 place-items-center rounded-xl border">
                  <WrenchIcon className="text-signal size-6" aria-hidden />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">Operations console</span>
                  <span className="text-muted-foreground block text-sm">Chaos actions, incidents and request lookup, inside this app</span>
                </span>
              </a>
            ) : (
              <div className="flex items-center gap-4 px-2 py-4">
                <span className="bg-card grid size-11 shrink-0 place-items-center rounded-xl border">
                  <WrenchIcon className="text-muted-foreground size-6" aria-hidden />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">Operations console</span>
                  <span className="text-muted-foreground block text-sm">Chaos actions, incidents and request lookup. Switch to erin, an operator, to open it.</span>
                </span>
              </div>
            )}
          </li>
        </ul>
      </section>

      <section aria-labelledby="stack-title">
        <h2 id="stack-title" className="mb-4 text-base font-semibold">Built with</h2>
        <ul className="flex flex-wrap gap-x-6 gap-y-4">
          {STACK.map((name) => (
            <li key={name} className="text-muted-foreground flex items-center gap-2 text-sm">
              <Mark glyph={name} className="text-foreground size-5" />
              {LOGOS[name].title}
            </li>
          ))}
        </ul>
      </section>
    </Page>
  );
}
