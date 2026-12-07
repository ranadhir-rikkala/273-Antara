import {
  ActivityIcon, ArrowRightIcon, BoxIcon, CloudIcon, CpuIcon, ExternalLinkIcon, GaugeIcon, GlobeIcon, HardDriveIcon,
  LayersIcon, LockIcon, type LucideIcon, MonitorIcon, RefreshCwIcon, RotateCwIcon, ScalingIcon, ServerIcon, ShieldCheckIcon, ShieldHalfIcon,
  SirenIcon, SplitIcon, TimerResetIcon, WorkflowIcon, WrenchIcon, ZapIcon,
} from "lucide-react";
import type { CSSProperties, ReactNode } from "react";
import { switchTo, usePeerHealth } from "@/components/deployment-switch";
import { LoadTestReplay } from "@/components/replay";
import { api } from "@/lib/api";
import { LOGOS, type LogoName } from "@/lib/logos";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

// The GKE deployment, drawn as it runs. Operators see live pod counts and queue backlogs on every box.

type Pod = { name: string; ready: boolean; node?: string };
type Queue = { name: string; backlog?: number };
type OpsLive = { pods?: Pod[]; nodes?: { name: string; ready: boolean }[]; queues?: Queue[] };

const GOOGLE = ["#4285F4", "#EA4335", "#FBBC05", "#34A853"];

function Mark({ name, size = 18 }: { name: LogoName; size?: number }) {
  const logo = LOGOS[name];
  const ink = logo.hex === "#000000";
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label={logo.title} className={cn(ink && "text-foreground")}>
      <path d={logo.path} fill={ink ? "currentColor" : logo.hex} />
    </svg>
  );
}

function Tile({ children, tint }: { children: ReactNode; tint?: string }) {
  return (
    <span
      className="bg-background flex size-8 shrink-0 items-center justify-center rounded-lg border shadow-[0_1px_0_rgba(0,0,0,0.04)]"
      style={tint ? { color: tint, background: `color-mix(in oklab, ${tint} 10%, var(--background))`, borderColor: `color-mix(in oklab, ${tint} 30%, var(--border))` } : undefined}
    >
      {children}
    </span>
  );
}

function GkeMark({ size = 40 }: { size?: number }) {
  return (
    <span className="relative inline-flex shrink-0 items-center justify-center rounded-2xl bg-white shadow-sm ring-1 ring-black/5" style={{ width: size, height: size }}>
      <svg width={size * 0.62} height={size * 0.62} viewBox="0 0 24 24" aria-label="Google Kubernetes Engine">
        <path d={LOGOS.kubernetes.path} fill="#4285F4" />
      </svg>
      <span className="absolute -right-1 -bottom-1 flex size-4 items-center justify-center rounded-full bg-white ring-1 ring-black/5">
        <svg width="11" height="11" viewBox="0 0 24 24"><path d={LOGOS.googleCloud.path} fill="#EA4335" /></svg>
      </span>
    </span>
  );
}

function count(live: OpsLive | undefined, pattern: RegExp): [number, number] | null {
  if (!live?.pods) return null;
  const pods = live.pods.filter((pod) => pattern.test(pod.name));
  return [pods.filter((pod) => pod.ready).length, pods.length];
}

type Service = { name: string; detail: string; logo?: LogoName; icon?: LucideIcon; tint?: string; replicas: string; pods: RegExp; scales?: string; href?: string };

function ServiceChip({ service, live }: { service: Service; live?: OpsLive }) {
  const now = count(live, service.pods);
  const body = (
    <>
      <Tile tint={service.tint}>{service.logo ? <Mark name={service.logo} /> : service.icon ? <service.icon className="size-4" /> : null}</Tile>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5 text-sm font-medium">
          <span className="truncate">{service.name}</span>
          {service.scales && <ZapIcon className="size-3 shrink-0 text-[#f2a600]" aria-label="scaled by KEDA" />}
        </span>
        <span className="text-faint block truncate text-[11px]">{service.detail}</span>
      </span>
      <span className="flex shrink-0 flex-col items-end gap-0.5">
        <span className="bg-muted text-muted-foreground rounded-full px-2 py-0.5 font-mono text-[10px] tabular-nums">
          {now ? `${now[0]}/${now[1]} live` : service.replicas}
        </span>
        {service.scales && <span className="text-faint text-[10px]">{service.scales}</span>}
      </span>
    </>
  );
  const className = "group bg-background/80 hover:border-foreground/20 flex items-center gap-2.5 rounded-xl border p-2 transition-colors";
  return service.href ? (
    <a href={service.href} target={service.href.startsWith("#") ? undefined : "_blank"} rel="noopener" className={className} title="Open its dashboard">{body}</a>
  ) : (
    <div className={className}>{body}</div>
  );
}

function Group({ title, note, children, className }: { title: string; note: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("bg-card/60 rounded-2xl border p-3", className)}>
      <div className="mb-2 flex items-baseline justify-between gap-2 px-1">
        <span className="text-xs font-semibold tracking-wide uppercase">{title}</span>
        <span className="text-faint truncate text-[11px]">{note}</span>
      </div>
      <div className="grid gap-1.5">{children}</div>
    </div>
  );
}

function FlowDown({ label, color }: { label?: string; color?: string }) {
  return (
    <div className="flex h-10 items-center justify-center gap-2" aria-hidden>
      <span className="flow-v h-full w-0.5 rounded-full" style={color ? ({ "--flow": color } as CSSProperties) : undefined} />
      {label && <span className="text-faint text-[11px]">{label}</span>}
    </div>
  );
}

function FlowRight() {
  return (
    <svg width="44" height="12" viewBox="0 0 44 12" className="text-signal hidden shrink-0 md:block" aria-hidden>
      <line x1="2" y1="6" x2="36" y2="6" stroke="currentColor" strokeWidth="2" className="flow-line" />
      <path d="M35 1.5 41 6l-6 4.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function EdgeBox({ title, detail, children }: { title: string; detail: string; children: ReactNode }) {
  return (
    <div className="bg-background flex min-w-0 flex-1 items-center gap-3 rounded-2xl border p-3 shadow-sm">
      {children}
      <span className="min-w-0">
        <span className="block truncate text-sm font-semibold">{title}</span>
        <span className="text-faint block truncate text-xs">{detail}</span>
      </span>
    </div>
  );
}

export function GkeArchitecturePage() {
  const { config, has, identity } = useSession();
  const operator = has("operators");
  const live = usePolled(operator ? () => api<OpsLive>("/ops/state") : null).data ?? undefined;
  const peer = config?.peer;
  const health = usePeerHealth(peer?.url);
  const project = config?.cloud_project || "antara-273-gke";
  const signoz = config?.signoz_url || "/signoz";
  const temporal = config?.temporal_url || "/temporal";
  const gke = (path: string) => `https://console.cloud.google.com/${path}${path.includes("?") ? "&" : "?"}project=${project}`;
  const backlog = (name: string) => live?.queues?.find((queue) => queue.name === name)?.backlog;
  const totalBacklog = live?.queues?.reduce((sum, queue) => sum + (queue.backlog || 0), 0);
  const readyNodes = live?.nodes?.filter((node) => node.ready).length;

  const edge: Service[] = [
    { name: "API", detail: "FastAPI · admission control, 429 + Retry-After", logo: "fastapi", replicas: "×2", pods: /^api-/, href: "/ops" },
    { name: "Model gateway", detail: "fair lanes per model copy, 429 when busy", icon: SplitIcon, tint: "#6a4ce2", replicas: "×2", pods: /^gateway-/, href: "/ops" },
  ];
  const workers: Service[] = [
    { name: "Agent workers", detail: `chat runs${backlog("agent") !== undefined ? ` · backlog ${backlog("agent")}` : ""}`, logo: "python", replicas: "2→4", pods: /^agent-/, scales: "KEDA", href: temporal },
    { name: "Ingest · CPU lane", detail: `embed + index${backlog("ingest-cpu") !== undefined ? ` · backlog ${backlog("ingest-cpu")}` : ""}`, icon: LayersIcon, tint: "#257de0", replicas: "2→4", pods: /^ingest-cpu-/, scales: "KEDA", href: temporal },
    { name: "Ingest · GPU lane", detail: "20 s fallback to CPU", icon: CpuIcon, tint: "#00b894", replicas: "×2", pods: /^ingest-gpu-/, href: temporal },
    { name: "Tool workers", detail: "effectively-once side effects", icon: WrenchIcon, tint: "#f47230", replicas: "2→3", pods: /^tools-/, scales: "KEDA", href: temporal },
    { name: "Reconciler", detail: "repairs stuck or corrupt docs", icon: RefreshCwIcon, tint: "#008a17", replicas: "×2", pods: /^reconciler-/, href: temporal },
  ];
  const orchestration: Service[] = [
    { name: "Temporal", detail: `durable workflows${totalBacklog !== undefined ? ` · ${totalBacklog} queued` : ""}`, logo: "temporal", replicas: "×2", pods: /^temporal-(?!ui|db)/, href: temporal },
    { name: "Temporal UI", detail: "every workflow's history", icon: WorkflowIcon, replicas: "×2", pods: /^temporal-ui-/, href: temporal },
  ];
  const state: Service[] = [
    { name: "App database", detail: "Postgres + pgvector · streaming standby", logo: "postgres", replicas: "1+1", pods: /^app-db-/, href: "/ops/kubernetes" },
    { name: "Temporal database", detail: "Postgres · streaming standby", logo: "postgres", replicas: "1+1", pods: /^temporal-db-/, href: "/ops/kubernetes" },
    { name: "Object store", detail: "SeaweedFS (S3) · async replica", icon: HardDriveIcon, tint: "#2E8C78", replicas: "1+1", pods: /^object-store-/, href: "/ops/kubernetes" },
  ];
  const observability: Service[] = [
    { name: "OTel collectors", detail: "traces, metrics, logs from every pod", logo: "openTelemetry", replicas: "×2", pods: /^otel-collector-/, href: signoz },
    { name: "SigNoz", detail: "dashboards, traces, LLM observability", icon: ActivityIcon, tint: "#E75E24", replicas: "×1", pods: /^signoz-0/, href: signoz },
    { name: "ClickHouse", detail: "telemetry store", logo: "clickhouse", replicas: "×1", pods: /^chi-signoz-/, href: signoz },
  ];
  const models: Service[] = [
    { name: "ollama-0", detail: "qwen2.5:7b · nomic-embed-text", logo: "ollama", replicas: "own node", pods: /^ollama-0$/, href: "/ops" },
    { name: "ollama-1", detail: "qwen2.5:7b · nomic-embed-text", logo: "ollama", replicas: "own node", pods: /^ollama-1$/, href: "/ops" },
  ];

  return (
    <div className="mx-auto w-full max-w-6xl px-5 pt-8 pb-20 md:px-10">
      <header className="relative overflow-hidden rounded-3xl border p-6 md:p-8" style={{ background: "radial-gradient(120% 140% at 100% 0%, color-mix(in oklab, #4285F4 14%, transparent), transparent 55%), radial-gradient(90% 120% at 0% 100%, color-mix(in oklab, #34A853 10%, transparent), transparent 60%), var(--card)" }}>
        <div className="absolute inset-x-0 top-0 flex h-1">{GOOGLE.map((color) => <span key={color} className="flex-1" style={{ background: color }} />)}</div>
        <div className="flex flex-wrap items-start justify-between gap-6">
          <div className="flex items-start gap-4">
            <GkeMark size={56} />
            <div>
              <p className="text-muted-foreground text-xs font-medium tracking-[0.18em] uppercase">Architecture</p>
              <h1 className="font-wordmark mt-1 text-2xl leading-tight font-semibold tracking-tight md:text-[2rem]">Antara on Google Kubernetes Engine</h1>
              <p className="text-muted-foreground mt-2 max-w-2xl text-sm leading-relaxed">
                A private IT and security helpdesk on a distributed RAG pipeline. Regional control plane, Arm node pools that scale themselves,
                durable Temporal workflows, and models that never leave the cluster. A complete VM deployment stays warm as standby.
              </p>
            </div>
          </div>
          <div className="bg-background/70 flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs backdrop-blur">
            <i className="live-dot bg-signal size-2 rounded-full" />
            You are on <b className="font-semibold">{config?.deployment || config?.environment || "Antara"}</b>
          </div>
        </div>
        <div className="mt-6 flex flex-wrap gap-2">
          {([
            [GlobeIcon, "Regional control plane · 3 zones"],
            [ServerIcon, `2 node pools · Arm T2A + Axion C4A${readyNodes ? ` · ${readyNodes} nodes ready` : ""}`],
            [ScalingIcon, "KEDA pods + Cluster Autoscaler nodes"],
            [LockIcon, "Dataplane V2 · default-deny egress"],
            [ShieldHalfIcon, "PodDisruptionBudgets · zone spread"],
          ] as [LucideIcon, string][]).map(([Icon, text]) => (
            <span key={text} className="bg-background/70 text-muted-foreground flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs backdrop-blur">
              <Icon className="size-3.5" /> {text}
            </span>
          ))}
        </div>
      </header>

      <section className="mt-8" aria-label="Request path">
        <div className="flex flex-col items-stretch gap-2 md:flex-row md:items-center">
          <EdgeBox title="People" detail="browser, any network"><Tile><MonitorIcon className="size-4" /></Tile></EdgeBox>
          <FlowRight />
          <EdgeBox title="Let's Encrypt TLS" detail="HTTPS on sslip.io"><Tile><Mark name="letsEncrypt" /></Tile></EdgeBox>
          <FlowRight />
          <EdgeBox title="Cloud Load Balancer" detail="regional static IP"><Tile><Mark name="googleCloud" /></Tile></EdgeBox>
          <FlowRight />
          <EdgeBox title="Traefik ingress" detail="retries · operators-only gate"><Tile><Mark name="traefik" /></Tile></EdgeBox>
        </div>
        <FlowDown label="HTTPS → api:8000" />

        <div className="relative rounded-3xl border-2 border-dashed p-3 md:p-5" style={{ borderColor: "color-mix(in oklab, #4285F4 40%, var(--border))" }}>
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <GkeMark size={34} />
              <div>
                <div className="text-sm font-semibold">GKE regional cluster · antara-gke</div>
                <div className="text-faint text-xs">Google Cloud · us-central1 · project {project}</div>
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {["a", "b", "c"].map((zone) => (
                <span key={zone} className="bg-background flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px]">
                  <Mark name="kubernetes" size={12} /> control plane · zone {zone}
                </span>
              ))}
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-[1fr_300px]">
            <div className="rounded-2xl border p-3" style={{ background: "color-mix(in oklab, #4285F4 4%, var(--background))" }}>
              <PoolHeader icon={ServerIcon} title="Node pool · apps" detail="t2a-standard-4 · Ampere Arm · zones a + b · autoscale 2→4 nodes" tint="#4285F4" href={gke("kubernetes/clusters/details/us-central1/antara-gke/nodes")} />
              <div className="grid gap-3 md:grid-cols-2">
                <Group title="Stateless edge" note="active / active">{edge.map((item) => <ServiceChip key={item.name} service={item} live={live} />)}</Group>
                <Group title="Orchestration" note="queues + durable state">{orchestration.map((item) => <ServiceChip key={item.name} service={item} live={live} />)}</Group>
                <Group title="Workers" note="pull from Temporal task queues" className="md:col-span-2">
                  <div className="grid gap-1.5 md:grid-cols-2">{workers.map((item) => <ServiceChip key={item.name} service={item} live={live} />)}</div>
                </Group>
                <Group title="State" note="primary + standby on persistent disks">{state.map((item) => <ServiceChip key={item.name} service={item} live={live} />)}</Group>
                <Group title="Observability" note="nothing leaves the cluster">{observability.map((item) => <ServiceChip key={item.name} service={item} live={live} />)}</Group>
              </div>
            </div>
            <div className="flex flex-col gap-3">
              <div className="rounded-2xl border p-3" style={{ background: "color-mix(in oklab, #34A853 5%, var(--background))" }}>
                <PoolHeader icon={CpuIcon} title="Node pool · models" detail="c4a-standard-8 · Google Axion · zones b + c · tainted" tint="#34A853" href={gke("kubernetes/clusters/details/us-central1/antara-gke/nodes")} />
                <div className="grid gap-1.5">{models.map((item) => <ServiceChip key={item.name} service={item} live={live} />)}</div>
                <div className="text-muted-foreground mt-3 grid gap-1.5 text-[11px] leading-relaxed">
                  <span className="flex items-center gap-1.5"><Mark name="qwen" size={13} /> qwen2.5:7b, 6 threads · temperature 0</span>
                  <span className="flex items-center gap-1.5"><HardDriveIcon className="size-3.5" /> Hyperdisk Balanced per copy</span>
                  <span className="flex items-center gap-1.5"><SplitIcon className="size-3.5" /> gateway balances both, digests pinned</span>
                </div>
              </div>
              <div className="bg-card/60 rounded-2xl border p-3">
                <div className="mb-2 px-1 text-xs font-semibold tracking-wide uppercase">Platform</div>
                <div className="grid gap-1.5">
                  {[
                    { icon: ZapIcon, tint: "#f2a600", title: "KEDA", text: "scales each worker on its queue backlog" },
                    { icon: ScalingIcon, tint: "#4285F4", title: "Cluster Autoscaler", text: "adds an Arm node when pods are pending" },
                    { icon: ShieldCheckIcon, tint: "#34A853", title: "NetworkPolicy", text: "default-deny, egress opened only for model pulls" },
                    { icon: BoxIcon, tint: "#1D63ED", title: "Artifact Registry", text: "arm64 images, pulled by every node" },
                  ].map((item) => (
                    <div key={item.title} className="bg-background/80 flex items-center gap-2.5 rounded-xl border p-2">
                      <Tile tint={item.tint}><item.icon className="size-4" /></Tile>
                      <span className="min-w-0"><span className="block text-sm font-medium">{item.title}</span><span className="text-faint block text-[11px]">{item.text}</span></span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>

        <FlowDown label="if GKE fails: one click" color="var(--waiting)" />
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-3xl border p-4 md:p-5" style={{ background: "color-mix(in oklab, var(--waiting) 7%, var(--card))" }}>
          <div className="flex items-center gap-3">
            <Tile tint="#A86F1D"><ServerIcon className="size-4" /></Tile>
            <div>
              <div className="text-sm font-semibold">Standby · the same stack on two Compute Engine VMs (k3s)</div>
              <div className="text-faint text-xs">project antara-273-demo · t2a-standard-4 server + c4a-standard-16 worker · 34 pods · its own data</div>
            </div>
          </div>
          {peer ? (
            <button
              type="button"
              onClick={() => switchTo(peer.url, identity?.user)}
              className="bg-foreground text-background flex h-10 items-center gap-2 rounded-full px-4 text-sm font-medium shadow-sm transition-opacity hover:opacity-90"
            >
              <i className={cn("size-2 rounded-full", health === "up" ? "bg-signal" : health === "down" ? "bg-destructive" : "bg-faint")} />
              Switch to {peer.name} <ArrowRightIcon className="size-4" />
            </button>
          ) : (
            <span className="text-faint text-xs">No standby configured here</span>
          )}
        </div>
      </section>

      <section className="mt-12">
        <SectionTitle eyebrow="See it move" title="Backpressure and autoscaling under a flood" />
        <LoadTestReplay />
      </section>

      <section className="mt-12">
        <SectionTitle eyebrow="Ten promises" title="Every distributed-systems mechanism, and where it lives" />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {PROMISES.map((item, index) => (
            <div key={item.title} className="bg-card/50 hover:bg-card flex flex-col gap-2 rounded-2xl border p-4 transition-colors">
              <div className="flex items-center justify-between">
                <Tile tint={item.tint}><item.icon className="size-4" /></Tile>
                <span className="text-faint font-mono text-xs">{String(index + 1).padStart(2, "0")}</span>
              </div>
              <div className="text-sm leading-snug font-semibold">{item.title}</div>
              <div className="text-muted-foreground text-xs leading-relaxed">{item.how}</div>
            </div>
          ))}
        </div>
        <p className="text-faint mt-3 text-xs">Plus: effectively-once tool effects (idempotency ledger), fan-out / fan-in incident dedup, and a data lifecycle that purges vectors, files and cache on delete.</p>
      </section>

      <section className="mt-12">
        <SectionTitle eyebrow="Dashboards" title="Everything above, live" />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Dashboard logo={<Tile tint="#E75E24"><ActivityIcon className="size-4" /></Tile>} title="SigNoz · Antara operations" text="Queue backlog, documents processing, 429s, model latency, KEDA replicas." href="/ops" who="operators" />
          <Dashboard logo={<Tile><Mark name="kubernetes" /></Tile>} title="SigNoz · Kubernetes" text="Nodes, pods and containers: CPU, memory, restarts." href="/ops/kubernetes" who="operators" />
          <Dashboard logo={<Tile><Mark name="openTelemetry" /></Tile>} title="SigNoz · traces and LLM calls" text="One trace per question across API, Temporal, gateway and model." href={`${signoz}/traces-explorer`} who="operators" />
          <Dashboard logo={<Tile><Mark name="temporal" /></Tile>} title="Temporal UI" text="Every workflow's event history, retries and signals." href={temporal} who="operators" />
          <Dashboard logo={<Tile tint="#6B6D73"><SirenIcon className="size-4" /></Tile>} title="Operations console" text="Chaos drills, egress boundary, incidents, load test replay." href="#operations" who="erin" internal />
          <Dashboard logo={<Tile><Mark name="googleCloud" /></Tile>} title="GKE workloads" text="Deployments, StatefulSets and their pods, by namespace." href={gke("kubernetes/workload/overview")} who="Google Cloud login" />
          <Dashboard logo={<GkeMark size={32} />} title="GKE nodes and autoscaling" text="Node pools across zones, autoscaler events, Arm machine types." href={gke("kubernetes/clusters/details/us-central1/antara-gke/nodes")} who="Google Cloud login" />
          <Dashboard logo={<Tile tint="#4285F4"><GaugeIcon className="size-4" /></Tile>} title="GKE observability" text="Cluster CPU, memory and pod health in Cloud Monitoring." href={gke("kubernetes/clusters/details/us-central1/antara-gke/observability")} who="Google Cloud login" />
          <Dashboard logo={<Tile><Mark name="docker" /></Tile>} title="Artifact Registry" text="The arm64 images every node pulls." href={gke(`artifacts/docker/${project}/us-central1/antara`)} who="Google Cloud login" />
        </div>
        {!operator && <p className="text-faint mt-3 text-xs">Switch to erin (operators) to see live pod counts on the diagram and to open the SigNoz and Temporal dashboards.</p>}
      </section>
    </div>
  );
}

function PoolHeader({ icon: Icon, title, detail, tint, href }: { icon: LucideIcon; title: string; detail: string; tint: string; href: string }) {
  return (
    <a href={href} target="_blank" rel="noopener" className="mb-3 flex items-center gap-2.5 px-1" title="Open in the Google Cloud console">
      <Tile tint={tint}><Icon className="size-4" /></Tile>
      <span className="min-w-0">
        <span className="flex items-center gap-1 text-sm font-semibold">{title} <ExternalLinkIcon className="text-faint size-3" /></span>
        <span className="text-faint block truncate text-[11px]">{detail}</span>
      </span>
    </a>
  );
}

function SectionTitle({ eyebrow, title }: { eyebrow: string; title: string }) {
  return (
    <div className="mb-4">
      <p className="text-muted-foreground text-xs font-medium tracking-[0.18em] uppercase">{eyebrow}</p>
      <h2 className="mt-1 text-xl font-semibold tracking-tight">{title}</h2>
    </div>
  );
}

function Dashboard({ logo, title, text, href, who, internal }: { logo: ReactNode; title: string; text: string; href: string; who: string; internal?: boolean }) {
  return (
    <a href={href} target={internal ? undefined : "_blank"} rel="noopener" className="group bg-card/50 hover:bg-card hover:border-foreground/20 flex gap-3 rounded-2xl border p-4 transition-colors">
      {logo}
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5 text-sm font-semibold">{title} <ExternalLinkIcon className="text-faint size-3 opacity-0 transition-opacity group-hover:opacity-100" /></span>
        <span className="text-muted-foreground mt-0.5 block text-xs leading-relaxed">{text}</span>
        <span className="text-faint mt-1.5 block text-[11px]">{who}</span>
      </span>
    </a>
  );
}

const PROMISES: { title: string; how: string; icon: LucideIcon; tint: string }[] = [
  { title: "Async messaging", how: "Services talk through five Temporal task queues, never direct calls.", icon: WorkflowIcon, tint: "#257de0" },
  { title: "Independent scaling", how: "KEDA scales each worker on its own backlog; Cluster Autoscaler adds Arm nodes.", icon: ScalingIcon, tint: "#f47230" },
  { title: "Load balancing", how: "Pull-based workers share queues; two API replicas behind the load balancer.", icon: SplitIcon, tint: "#00b894" },
  { title: "Backpressure", how: "API answers 429 past 60 documents in flight; the gateway 429s a busy model.", icon: GaugeIcon, tint: "#f2a600" },
  { title: "Reliable messaging", how: "Approval signals are stored by Temporal and survive worker downtime.", icon: CloudIcon, tint: "#ee7fac" },
  { title: "Retries", how: "Fast retries for chat, patient ones for background embedding; Traefik retries the API.", icon: RotateCwIcon, tint: "#008a17" },
  { title: "Failure recovery", how: "Durable workflows resume on another pod, node or zone; PDBs keep one up.", icon: TimerResetIcon, tint: "#6a4ce2" },
  { title: "State reconciliation", how: "The reconciler repairs stuck or corrupted documents every 30 s.", icon: RefreshCwIcon, tint: "#ec4647" },
  { title: "Distributed monitoring", how: "OpenTelemetry from every pod into SigNoz, inside the cluster.", icon: ActivityIcon, tint: "#257de0" },
  { title: "Capability-aware scheduling", how: "Models get their own tainted Axion pool; the GPU lane falls back to CPU in 20 s.", icon: CpuIcon, tint: "#f47230" },
];
