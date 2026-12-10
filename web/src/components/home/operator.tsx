import { ActionList, ChartCard, COLORS, TimeChart, timeTable } from "@/components/insights/charts";
import { relative } from "@/components/insights/format";
import { useInsight, values, type Overview } from "@/components/insights/data";
import { Num, StatusIcon } from "@/components/num";
import { api } from "@/lib/api";
import { tidyText } from "@/lib/numerals";
import { groupAlerts, modelAlerts, modelTile, nodeLabels, podAlerts } from "@/lib/ops";
import { usePolled } from "@/lib/session";
import { cn } from "@/lib/utils";
import type { AlertRow } from "@/pages/alerts";
import { Band, busy, Clear, Kpi, Loading, Pane, Strip } from "./frame";

const ALERT_TONE: Record<string, "bad" | "warn" | ""> = { critical: "bad", error: "bad", warning: "warn", info: "" };
const TONE_TEXT = { good: "text-num-good", warn: "text-num-warn", bad: "text-num-bad" };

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

function NodeCard({ node, label, pods }: { node: NodeRow; label: string; pods: Pod[] }) {
  const ready = pods.filter((pod) => pod.ready && !pod.terminating).length;
  const healthy = node.ready && node.schedulable && ready === pods.length;
  const apps = [...new Set(pods.map((pod) => pod.app))].sort();
  return (
    <div className="bg-background/60 grid min-w-0 gap-2.5 rounded-xl border px-3.5 py-3">
      <div className="flex min-w-0 items-center justify-between gap-3">
        <span className="flex min-w-0 items-center gap-2">
          <StatusIcon tone={!node.ready ? "bad" : healthy ? "good" : "warn"} label={!node.ready ? "Node not ready" : !node.schedulable ? "Cordoned" : healthy ? "Healthy" : "Some pods not ready"} />
          <span className="min-w-0 truncate font-mono text-xs" title={node.name}>{label}</span>
          <span className="text-faint shrink-0 text-[11px] whitespace-nowrap">{node.control_plane ? "control plane" : "worker"}{node.schedulable ? "" : " · cordoned"}</span>
        </span>
        <span className="shrink-0 text-sm font-medium whitespace-nowrap">
          <Num value={ready} tone={ready < pods.length ? "warn" : undefined} />
          <span className="text-faint"> / </span>
          <Num value={pods.length} plain />
          <span className="num-unit" data-at="end">pods</span>
        </span>
      </div>
      <div className="flex min-w-0 flex-wrap gap-1" aria-label={`${ready} of ${pods.length} pods ready on ${node.name}`}>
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
  const { data: firing } = usePolled(() => api<{ alerts: AlertRow[] }>("/alerts?show=firing"));
  if (!state && !error && !overview) return <Loading />;
  const summary = state?.summary;
  const rejected = state?.metrics ? (state.metrics.rejected_429 ?? 0) + (state.metrics.model_busy_429 ?? 0) : null;
  const counted = state?.metrics ? state.metrics.rejected_429 != null || state.metrics.model_busy_429 != null : false;
  const pods = state?.pods || [];
  const nodes = state?.nodes || [];
  const queues = (state?.queues || []).filter((queue) => !queue.error);
  const answers = overview ? [{ key: "answers", label: "answers", color: COLORS[0], values: values(overview.trend, "answers") }] : [];
  const alerts = firing?.alerts || [];
  const groups = groupAlerts(alerts);
  const podAlerting = podAlerts(alerts);
  const modelFiring = modelAlerts(alerts);
  const model = modelTile(state?.model, modelFiring);
  const labels = nodeLabels(nodes.map((node) => node.name));
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi
          label="Pods ready"
          value={summary ? <><Num value={summary.pods_ready} /><span className="text-faint text-lg font-normal"> / </span><Num value={summary.pods_total} plain /></> : <Num value={null} />}
          tone={summary ? (summary.pods_ready < summary.pods_total || podAlerting ? "warn" : "good") : "neutral"}
          foot={firing && podAlerting ? <a href="#alerts" className="text-num-warn hover:underline">{podAlerting} pod {podAlerting === 1 ? "alert" : "alerts"} firing</a> : `${nodes.length || "–"} nodes · ${summary?.workflows_running ?? "–"} workflows running`}
        />
        <Kpi label="Queue backlog" value={<Num value={summary?.backlog} />} tone={summary ? (summary.backlog > 50 ? "bad" : summary.backlog > 0 ? "warn" : "good") : "neutral"} foot="tasks waiting for a worker" />
        <Kpi
          label="Rejected with 429"
          value={<Num value={rejected} />}
          tone={rejected == null ? "neutral" : rejected > 0 ? "warn" : "good"}
          foot={
            !state?.metrics ? (
              "metrics unavailable here"
            ) : counted ? (
              <>API <Num value={state.metrics.rejected_429 ?? 0} plain /> · model <Num value={state.metrics.model_busy_429 ?? 0} plain /></>
            ) : (
              <span title="The counters appear in SigNoz after the first rejection since the pods started">no rejections recorded yet</span>
            )
          }
        />
        <Kpi label="Open incidents" value={<Num value={summary?.incidents_open ?? overview?.tiles.incidents_open} />} tone={(summary?.incidents_open ?? overview?.tiles.incidents_open) ? "warn" : "good"} foot={overview ? <><Num value={overview.tiles.incident_reports_open} plain /> reports folded in</> : undefined} />
        <Kpi
          label="Model"
          value={model ? <span className={TONE_TEXT[model.tone]}>{model.word}</span> : <Num value={null} />}
          tone={model?.tone ?? "neutral"}
          foot={modelFiring.length ? <a href="#alerts" className="text-num-warn hover:underline">{modelFiring[0].name}{modelFiring.length > 1 ? ` +${modelFiring.length - 1}` : ""} firing</a> : "through the model gateway"}
        />
      </Strip>
      <Band label="Needs your action" className="lg:grid-cols-12">
        <Pane title="Alerts" count={alerts.length} tone={groups.some((group) => ALERT_TONE[group.severity] === "bad") ? "bad" : alerts.length ? "warn" : "good"} link={{ label: "All alerts", href: "#alerts" }} about="SigNoz alerts firing now. Repeats of one rule are folded into one row.">
          {firing ? (
            groups.length ? (
              <ActionList
                items={groups.slice(0, 8).map((group) => {
                  const [first] = group.alerts;
                  const many = group.alerts.length > 1;
                  return {
                    key: group.name,
                    tone: ALERT_TONE[group.severity] ?? "",
                    title: many ? `${group.name} · ${group.alerts.length} firing` : group.name,
                    detail: tidyText(many ? group.subjects.join(", ") || first.summary : first.summary),
                    when: `firing ${relative(first.fired_at)}`,
                    href: "#alerts",
                  };
                })}
                empty=""
              />
            ) : (
              <Clear>No SigNoz alert is firing.</Clear>
            )
          ) : (
            <Loading />
          )}
        </Pane>
      </Band>
      {nodes.length > 0 && (
        <Band label="Cluster">
          <Pane title="Pods per node" about="Where each pod runs right now. ×2 means two copies on that node; a chip turns amber when a pod is not ready." link={{ label: "Controls", href: "#operations" }}>
            <div className="grid min-w-0 gap-2.5 sm:grid-cols-[repeat(auto-fill,minmax(19rem,1fr))]">
              {nodes.map((node) => <NodeCard key={node.name} node={node} label={labels[node.name]} pods={pods.filter((pod) => pod.node === node.name)} />)}
            </div>
          </Pane>
        </Band>
      )}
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
