import { ActionList, ChartCard, COLORS, TimeChart, timeTable } from "@/components/insights/charts";
import { relative } from "@/components/insights/format";
import { useInsight, values, type Overview } from "@/components/insights/data";
import { Num, StatusIcon } from "@/components/num";
import { api } from "@/lib/api";
import { usePolled } from "@/lib/session";
import { cn } from "@/lib/utils";
import { Band, busy, Clear, Kpi, Loading, Pane, Strip } from "./frame";

const WHEN: Record<string, string> = { ticket: "due", grant: "lease ends", approval: "asked", incident: "opened", document: "since" };

type Pod = { name: string; app: string; ready: boolean; terminating: boolean; restarts: number; node: string | null };
type NodeRow = { name: string; ready: boolean; schedulable: boolean; control_plane: boolean };
type OpsState = {
  summary?: { pods_ready: number; pods_total: number; backlog: number; workflows_running: number; incidents_open: number };
  queues?: { name: string; backlog?: number; pollers?: number; error?: string }[];
  pods?: Pod[];
  nodes?: NodeRow[];
  model?: { ok: boolean };
  metrics?: { rejected_429: number | null; model_busy_429: number | null };
};

function NodeCard({ node, pods }: { node: NodeRow; pods: Pod[] }) {
  const ready = pods.filter((pod) => pod.ready && !pod.terminating).length;
  const healthy = node.ready && node.schedulable && ready === pods.length;
  const apps = [...new Set(pods.map((pod) => pod.app))].sort();
  return (
    <div className="bg-background/60 grid gap-2.5 rounded-xl border px-3.5 py-3">
      <div className="flex items-center justify-between gap-3">
        <span className="flex min-w-0 items-center gap-2">
          <StatusIcon tone={!node.ready ? "bad" : healthy ? "good" : "warn"} label={!node.ready ? "Node not ready" : !node.schedulable ? "Cordoned" : healthy ? "Healthy" : "Some pods not ready"} />
          <span className="truncate font-mono text-xs">{node.name}</span>
          <span className="text-faint text-[11px]">{node.control_plane ? "control plane" : "worker"}{node.schedulable ? "" : " · cordoned"}</span>
        </span>
        <span className="text-sm font-medium">
          <Num value={ready} tone={ready < pods.length ? "warn" : undefined} />
          <span className="text-faint"> / </span>
          <Num value={pods.length} plain />
          <span className="num-unit" data-at="end">pods</span>
        </span>
      </div>
      <div className="flex flex-wrap gap-1" aria-label={`${ready} of ${pods.length} pods ready on ${node.name}`}>
        {apps.map((app) => {
          const mine = pods.filter((pod) => pod.app === app);
          const down = mine.some((pod) => !pod.ready || pod.terminating);
          return (
            <span
              key={app}
              title={mine.map((pod) => `${pod.name}${pod.ready ? "" : " (not ready)"}${pod.restarts ? `, ${pod.restarts} restarts` : ""}`).join("\n")}
              className={cn("inline-flex h-6 items-center gap-1 rounded-md border px-1.5 text-[11px]", down ? "border-num-warn/40 bg-num-warn/10 text-num-warn" : "text-muted-foreground bg-card")}
            >
              <i className={cn("size-1.5 rounded-full", down ? "ring-num-warn ring-1" : "bg-num-good")} aria-hidden />
              {app}
              {mine.length > 1 && <span className="num text-faint">×{mine.length}</span>}
            </span>
          );
        })}
      </div>
    </div>
  );
}

export function OperatorHome() {
  const { data: state, error } = usePolled(() => api<OpsState>("/ops/state"));
  const { data: overview } = useInsight<Overview>("overview", "24h");
  if (!state && !error && !overview) return <Loading />;
  const summary = state?.summary;
  const rejected = state?.metrics ? (state.metrics.rejected_429 ?? 0) + (state.metrics.model_busy_429 ?? 0) : null;
  const pods = state?.pods || [];
  const nodes = state?.nodes || [];
  const queues = (state?.queues || []).filter((queue) => !queue.error);
  const answers = overview ? [{ key: "answers", label: "answers", color: COLORS[0], values: values(overview.trend, "answers") }] : [];
  const alerts = overview?.attention || [];
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi
          label="Pods ready"
          value={summary ? <><Num value={summary.pods_ready} /><span className="text-faint text-lg font-normal"> / </span><Num value={summary.pods_total} plain /></> : <Num value={null} />}
          tone={summary ? (summary.pods_ready < summary.pods_total ? "warn" : "good") : "neutral"}
          foot={`${nodes.length || "–"} nodes · ${summary?.workflows_running ?? "–"} workflows running`}
        />
        <Kpi label="Queue backlog" value={<Num value={summary?.backlog} />} tone={summary ? (summary.backlog > 50 ? "bad" : summary.backlog > 0 ? "warn" : "good") : "neutral"} foot="tasks waiting for a worker" />
        <Kpi
          label="Rejected with 429"
          value={<Num value={rejected} />}
          tone={rejected == null ? "neutral" : rejected > 0 ? "warn" : "good"}
          foot={state?.metrics ? <>API <Num value={state.metrics.rejected_429} plain /> · model <Num value={state.metrics.model_busy_429} plain /></> : "metrics unavailable here"}
        />
        <Kpi label="Open incidents" value={<Num value={summary?.incidents_open ?? overview?.tiles.incidents_open} />} tone={(summary?.incidents_open ?? overview?.tiles.incidents_open) ? "warn" : "good"} foot={overview ? <><Num value={overview.tiles.incident_reports_open} plain /> reports folded in</> : undefined} />
        <Kpi
          label="Model"
          value={state?.model ? <span className={state.model.ok ? "text-num-good" : "text-num-bad"}>{state.model.ok ? "Serving" : "Down"}</span> : <Num value={null} />}
          tone={state?.model ? (state.model.ok ? "good" : "bad") : "neutral"}
          foot="through the model gateway"
        />
      </Strip>
      <Band label="Needs your action" className="lg:grid-cols-12">
        <Pane className="lg:col-span-7" title="Alerts" count={alerts.length} tone={alerts.some((item) => item.tone === "bad") ? "bad" : alerts.length ? "warn" : "good"} link={{ label: "Operations", href: "#operations" }} about="Late revocations, tickets past SLA, escalations, open incidents and documents the reconciler should repair.">
          {overview ? (
            alerts.length ? (
              <ActionList items={alerts.slice(0, 8).map((item, index) => ({ key: `${item.kind}-${index}`, tone: item.tone, title: item.title, detail: item.detail, when: `${WHEN[item.kind] || ""} ${relative(item.at)}`.trim(), href: item.href }))} empty="" />
            ) : (
              <Clear>Nothing needs attention right now.</Clear>
            )
          ) : (
            <Loading />
          )}
        </Pane>
        {nodes.length > 0 && (
          <Pane className="lg:col-span-5" title="Pods per node" about="Every service runs one pod per node; a chip turns amber when a pod is not ready." link={{ label: "Controls", href: "#operations" }}>
            <div className="grid gap-2.5">
              {nodes.map((node) => <NodeCard key={node.name} node={node} pods={pods.filter((pod) => pod.node === node.name)} />)}
            </div>
          </Pane>
        )}
      </Band>
      {overview && busy(answers) && (
        <Band label="Trends">
          <ChartCard title="Answers per hour" about="Questions the assistant finished in the last 24 hours, whatever the outcome." table={timeTable(overview.trend.buckets, answers, "24h")}>
            <TimeChart buckets={overview.trend.buckets} series={answers} range="24h" stacked label="Answers per hour" height={160} />
          </ChartCard>
        </Band>
      )}
      {queues.length > 0 && (
        <Band label="Detail">
          <Pane title="Task queues" about="Temporal task queues: backlog is work waiting, pollers are workers ready to take it. KEDA adds workers when backlog grows.">
            <table className="w-full text-sm">
              <thead className="text-faint text-xs">
                <tr>
                  <th scope="col" className="pb-2 text-start font-normal">Queue</th>
                  <th scope="col" className="pb-2 ps-3 text-end font-normal">Backlog</th>
                  <th scope="col" className="pb-2 ps-3 text-end font-normal">Workers polling</th>
                </tr>
              </thead>
              <tbody>
                {queues.map((queue) => (
                  <tr key={queue.name} className="border-t">
                    <td className="py-2 font-mono text-xs">{queue.name}</td>
                    <td className="py-2 ps-3 text-end"><Num value={queue.backlog} tone={queue.backlog ? (queue.backlog > 50 ? "bad" : "warn") : undefined} /></td>
                    <td className="py-2 ps-3 text-end"><Num value={queue.pollers} tone={queue.pollers === 0 ? "bad" : undefined} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Pane>
        </Band>
      )}
    </div>
  );
}
