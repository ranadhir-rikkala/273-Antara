import { ActivityIcon, BotIcon, CpuIcon, FileStackIcon, FileUpIcon, GaugeIcon, GlobeIcon, HardDriveIcon, MessageSquareTextIcon, RefreshCwIcon, RouteIcon, WrenchIcon, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { LOGOS, type LogoName } from "@/lib/logos";
import { cn } from "@/lib/utils";

type Glyph = LogoName | LucideIcon;
type Kind = "main" | "data" | "control" | "fallback";
type Box = { id: string; x: number; y: number; w: number; h: number; glyph?: Glyph; title: string; note?: string; pods?: string; standby?: boolean; badge?: string };
type Edge = { from: string; to: string; d: string; kind: Kind; label?: string; lx?: number; ly?: number };
type Trace = { key: string; label: string; icon: LucideIcon; path: string; seconds: number; steps: string[] };

const INK: LogoName[] = ["temporal", "ollama", "openTelemetry", "letsEncrypt", "helm"];

const NODES: Box[] = [
  { id: "browser", x: 12, y: 196, w: 104, h: 56, glyph: GlobeIcon, title: "Browser", note: "Helpdesk app" },
  { id: "traefik", x: 148, y: 196, w: 112, h: 56, glyph: "traefik", title: "Traefik", note: "TLS certificate" },
  { id: "api", x: 292, y: 196, w: 120, h: 56, glyph: "fastapi", title: "API", pods: "×2", note: "Admission control", badge: "429" },
  { id: "gateway", x: 900, y: 196, w: 116, h: 56, glyph: RouteIcon, title: "Gateway", pods: "×2", note: "Model lanes", badge: "429" },
  { id: "ollama0", x: 1076, y: 116, w: 112, h: 56, glyph: "ollama", title: "ollama-0", note: "qwen2.5:7b" },
  { id: "ollamab", x: 1076, y: 196, w: 112, h: 56, glyph: "ollama", title: "ollama-b", note: "qwen2.5:7b" },
  { id: "ollama1", x: 1076, y: 296, w: 112, h: 56, glyph: "ollama", title: "ollama-1", note: "Standby copy", standby: true },
  { id: "s3", x: 292, y: 452, w: 120, h: 56, glyph: HardDriveIcon, title: "SeaweedFS", note: "Uploaded files" },
  { id: "keda", x: 468, y: 452, w: 168, h: 56, glyph: GaugeIcon, title: "KEDA", note: "Scales on backlog" },
  { id: "appdb", x: 690, y: 452, w: 150, h: 56, glyph: "postgres", title: "Postgres", note: "pgvector, tickets" },
  { id: "reconciler", x: 900, y: 452, w: 116, h: 56, glyph: RefreshCwIcon, title: "Reconciler", note: "Repairs drift" },
  { id: "signoz", x: 1076, y: 452, w: 112, h: 56, glyph: ActivityIcon, title: "SigNoz", note: "OTel, every pod" },
];

const QUEUES = [
  { id: "agent", queue: "agent", y: 104, worker: "Agent", glyph: BotIcon, pods: "2–4" },
  { id: "tools", queue: "tools", y: 160, worker: "Tools", glyph: WrenchIcon, pods: "2–3" },
  { id: "ingestgpu", queue: "ingest-gpu", y: 250, worker: "Ingest GPU", glyph: CpuIcon, pods: "2" },
  { id: "ingestcpu", queue: "ingest-cpu", y: 340, worker: "Ingest CPU", glyph: FileStackIcon, pods: "2–4" },
];

const EDGES: Edge[] = [
  { from: "browser", to: "traefik", d: "M116 224 H148", kind: "main" },
  { from: "traefik", to: "api", d: "M260 224 H292", kind: "main" },
  { from: "api", to: "temporal", d: "M412 224 H468", kind: "main", label: "workflow", lx: 440, ly: 216 },
  ...QUEUES.map((q) => ({ from: "temporal", to: q.id, d: `M622 ${q.y + 20} H690`, kind: "main" as Kind, label: q.id === "agent" ? "pull" : undefined, lx: 656, ly: q.y + 12 })),
  { from: "agent", to: "gateway", d: "M840 124 C870 124 870 214 900 214", kind: "main", label: "chat", lx: 878, ly: 150 },
  { from: "ingestgpu", to: "gateway", d: "M840 270 C870 270 870 234 900 234", kind: "data" },
  { from: "ingestcpu", to: "gateway", d: "M840 360 C878 360 870 240 900 240", kind: "data", label: "embed", lx: 880, ly: 318 },
  { from: "gateway", to: "ollama0", d: "M1016 214 C1046 214 1046 144 1076 144", kind: "main", label: "balanced", lx: 1046, ly: 168 },
  { from: "gateway", to: "ollamab", d: "M1016 224 H1076", kind: "main" },
  { from: "gateway", to: "ollama1", d: "M1016 240 C1046 240 1046 324 1076 324", kind: "fallback", label: "failover", lx: 1046, ly: 296 },
  { from: "ingestgpu", to: "ingestcpu", d: "M496 290 V340", kind: "fallback", label: "20 s, no GPU", lx: 558, ly: 320 },
  { from: "api", to: "s3", d: "M352 252 V452", kind: "data", label: "upload", lx: 352, ly: 360 },
  { from: "ingestcpu", to: "appdb", d: "M765 380 V452", kind: "data", label: "vectors, cache, ledger", lx: 765, ly: 422 },
  { from: "temporal", to: "keda", d: "M552 396 V452", kind: "control", label: "backlog", lx: 552, ly: 428 },
  { from: "keda", to: "ingestcpu", d: "M636 470 C672 470 672 372 690 372", kind: "control", label: "adds pods", lx: 668, ly: 432 },
  { from: "reconciler", to: "appdb", d: "M900 480 H840", kind: "control", label: "repair", lx: 870, ly: 472 },
];

const TRACES: Trace[] = [
  {
    key: "question",
    label: "Follow a question",
    icon: MessageSquareTextIcon,
    path: "M64 224 H352 H552 V124 H765 L958 224 L1132 144",
    seconds: 3.4,
    steps: [
      "Your browser sends the question over HTTPS. Traefik passes it to one of the two API pods.",
      "The API admits it, or answers 429 when too much is already in flight.",
      "The API starts a durable workflow. Temporal puts its first step on the agent queue.",
      "Whichever agent pod is free pulls the step and searches Postgres for the right passages and cached answers.",
      "The gateway sends the prompt to the less busy model copy, or answers 429 when every slot is taken.",
      "The answer and its citations are saved, and the browser picks them up.",
    ],
  },
  {
    key: "document",
    label: "Follow a document",
    icon: FileUpIcon,
    path: "M64 224 H352 V480 V224 H552 V270 V360 H765 L958 234 L1132 224 L958 234 L765 360 V480",
    seconds: 5,
    steps: [
      "The file arrives at an API pod, which stores it in SeaweedFS.",
      "Temporal puts the work on the GPU lane first.",
      "If no GPU worker starts it within 20 seconds, the CPU lane takes it.",
      "An ingest pod splits it into chunks and asks the gateway for embeddings.",
      "The vectors land in Postgres with pgvector, and the document is ready to answer from.",
    ],
  },
];

const STROKE: Record<Kind, string> = {
  main: "stroke-signal",
  data: "stroke-muted-foreground",
  control: "stroke-muted-foreground",
  fallback: "stroke-waiting",
};

function FlowGlyph({ glyph, x, y, size = 18, className }: { glyph: Glyph; x: number; y: number; size?: number; className?: string }) {
  if (typeof glyph !== "string") {
    const Icon = glyph;
    return <Icon x={x} y={y} width={size} height={size} className={className} aria-hidden />;
  }
  const logo = LOGOS[glyph];
  return (
    <svg x={x} y={y} width={size} height={size} viewBox="0 0 24 24" aria-hidden>
      <path d={logo.path} className={INK.includes(glyph) ? "fill-foreground" : undefined} fill={INK.includes(glyph) ? undefined : logo.hex} />
    </svg>
  );
}

function reducedMotion() {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function FlowDiagram({ lit }: { lit: (id: string) => boolean | null }) {
  const [trace, setTrace] = useState<Trace | null>(null);
  const [run, setRun] = useState(0);
  const motion = useRef<SVGAnimateMotionElement>(null);

  useEffect(() => {
    if (trace && !reducedMotion()) motion.current?.beginElement();
  }, [trace, run]);

  const dim = (id: string) => lit(id) === false;
  const edgeDim = (edge: Edge) => dim(edge.from) || dim(edge.to);
  const follow = (next: Trace) => {
    setTrace(trace?.key === next.key ? null : next);
    setRun((value) => value + 1);
  };

  return (
    <div>
      <div className="mb-3 flex flex-wrap gap-2">
        {TRACES.map((item) => {
          const on = trace?.key === item.key;
          const Icon = item.icon;
          return (
            <button
              key={item.key}
              type="button"
              aria-pressed={on}
              onClick={() => follow(item)}
              className={cn(
                "inline-flex h-8 items-center gap-2 rounded-full border px-3 text-sm transition-colors",
                on ? "border-signal bg-signal/12" : "bg-background hover:bg-accent",
              )}
            >
              <Icon className="text-signal size-4" aria-hidden />
              {item.label}
            </button>
          );
        })}
      </div>

      <div className="bg-card hidden overflow-x-auto rounded-2xl border p-2 md:block">
        <svg viewBox="0 50 1200 470" className="h-auto w-full min-w-[920px]" role="img" aria-label="How requests and documents flow: browser, Traefik, two API pods, Temporal task queues, worker pools scaled by KEDA, the model gateway and the model copies, with Postgres, SeaweedFS, the reconciler and SigNoz alongside.">
          <defs>
            {(Object.keys(STROKE) as Kind[]).map((kind) => (
              <marker key={kind} id={`flow-arrow-${kind}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0 1 L9 5 L0 9 z" className={kind === "main" ? "fill-signal" : kind === "fallback" ? "fill-waiting" : "fill-muted-foreground"} />
              </marker>
            ))}
          </defs>

          <g className={cn("transition-opacity duration-300", dim("temporal") && "opacity-25")}>
            <rect x={468} y={60} width={168} height={336} rx={16} className="fill-background stroke-border" strokeWidth={1.5} />
            <FlowGlyph glyph="temporal" x={482} y={72} size={18} className="text-foreground" />
            <text x={506} y={86} className="fill-foreground text-[13px] font-semibold">Temporal ×2</text>
            {QUEUES.map((q) => (
              <g key={q.id}>
                <rect x={482} y={q.y} width={140} height={40} rx={9} className="fill-card stroke-border" />
                <text x={496} y={q.y + 25} className="fill-muted-foreground text-[12px]">{q.queue}</text>
                <text x={608} y={q.y + 25} textAnchor="end" className="fill-faint text-[11px]">queue</text>
              </g>
            ))}
          </g>

          {EDGES.map((edge, index) => (
            <g key={index} className={cn("transition-opacity duration-300", edgeDim(edge) && "opacity-15")}>
              <path
                d={edge.d}
                fill="none"
                className={STROKE[edge.kind]}
                strokeWidth={edge.kind === "main" ? 2 : 1.5}
                strokeDasharray={edge.kind === "control" ? "2 4" : edge.kind === "fallback" ? "6 4" : undefined}
                strokeLinecap="round"
                markerEnd={`url(#flow-arrow-${edge.kind})`}
              />
              {edge.label && (
                <text
                  x={edge.lx}
                  y={edge.ly}
                  textAnchor="middle"
                  className={cn("text-[11px]", edge.kind === "fallback" ? "fill-waiting" : "fill-muted-foreground")}
                  style={{ paintOrder: "stroke", stroke: "var(--card)", strokeWidth: 4, strokeLinejoin: "round" }}
                >
                  {edge.label}
                </text>
              )}
            </g>
          ))}

          {QUEUES.map((q) => (
            <g key={q.id} className={cn("transition-opacity duration-300", dim(q.id) && "opacity-25")}>
              <rect x={690} y={q.y} width={150} height={40} rx={10} className={cn("fill-background", lit(q.id) ? "stroke-signal" : "stroke-border")} strokeWidth={lit(q.id) ? 2 : 1.5} />
              <FlowGlyph glyph={q.glyph} x={700} y={q.y + 11} size={18} className="text-foreground" />
              <text x={724} y={q.y + 25} className="fill-foreground text-[12.5px] font-medium">{q.worker}</text>
              <text x={832} y={q.y + 25} textAnchor="end" className="fill-muted-foreground text-[11px] tabular-nums">{q.pods.includes("–") ? q.pods : `×${q.pods}`}</text>
            </g>
          ))}

          {NODES.map((node) => (
            <g key={node.id} className={cn("transition-opacity duration-300", dim(node.id) && "opacity-25")}>
              <rect
                x={node.x}
                y={node.y}
                width={node.w}
                height={node.h}
                rx={12}
                className={cn("fill-background", node.standby ? "stroke-waiting" : lit(node.id) ? "stroke-signal" : "stroke-border")}
                strokeWidth={lit(node.id) ? 2 : 1.5}
                strokeDasharray={node.standby ? "5 4" : undefined}
              />
              {node.glyph && <FlowGlyph glyph={node.glyph} x={node.x + 10} y={node.y + 10} size={18} className={node.standby ? "text-waiting" : "text-foreground"} />}
              <text x={node.x + 34} y={node.y + 24} className="fill-foreground text-[13px] font-semibold">
                {node.title}
                {node.pods && <tspan className="fill-muted-foreground text-[11px] font-normal" dx={5}>{node.pods}</tspan>}
              </text>
              {node.note && <text x={node.x + 10} y={node.y + 44} className={cn("text-[11px]", node.standby ? "fill-waiting" : "fill-muted-foreground")}>{node.note}</text>}
              {node.badge && (
                <g>
                  <rect x={node.x + node.w - 34} y={node.y - 10} width={38} height={20} rx={10} className="fill-background stroke-waiting" />
                  <text x={node.x + node.w - 15} y={node.y + 4} textAnchor="middle" className="fill-waiting text-[11px] font-semibold">{node.badge}</text>
                </g>
              )}
            </g>
          ))}

          {trace && (
            <g key={`${trace.key}-${run}`} pointerEvents="none">
              <path d={trace.path} fill="none" className="stroke-signal" strokeWidth={6} strokeOpacity={0.22} strokeLinejoin="round" strokeLinecap="round" />
              {!reducedMotion() && (
                <circle r={7} className="fill-signal stroke-background" strokeWidth={2.5}>
                  <animateMotion ref={motion} begin="indefinite" dur={`${trace.seconds}s`} fill="freeze" path={trace.path} calcMode="linear" />
                </circle>
              )}
            </g>
          )}
        </svg>
      </div>

      <p className="text-muted-foreground mt-3 hidden flex-wrap gap-x-5 gap-y-1 text-xs md:flex">
        <Legend className="bg-signal h-0.5">Request path</Legend>
        <Legend className="bg-muted-foreground h-0.5">Data</Legend>
        <Legend className="border-muted-foreground h-0 border-t-2 border-dotted">Control</Legend>
        <Legend className="border-waiting h-0 border-t-2 border-dashed">Fallback and failover</Legend>
        <span className="inline-flex items-center gap-1.5"><span className="border-waiting text-waiting rounded-full border px-1.5 text-[10px] font-semibold">429</span> pushes back when full</span>
      </p>

      {trace && (
        <ol aria-live="polite" className="mt-4 grid gap-x-6 gap-y-2 text-sm md:grid-cols-2">
          {trace.steps.map((step, index) => (
            <li key={index} className="flex gap-3">
              <span className="font-wordmark text-signal w-4 shrink-0 text-xs leading-5 tabular-nums">{index + 1}</span>
              <span className="text-muted-foreground leading-snug">{step}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function Legend({ className, children }: { className: string; children: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <i aria-hidden className={cn("inline-block w-6", className)} />
      {children}
    </span>
  );
}
