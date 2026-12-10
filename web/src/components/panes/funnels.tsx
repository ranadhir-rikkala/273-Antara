import { DataTable } from "@/components/insights/charts";
import { compact, duration, percent } from "@/components/insights/format";
import { Num } from "@/components/num";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { Pane, Standalone } from "./impact";
import { windowName, type Impact } from "./impact-data";

type Step = { key: string; label: string; value: number; depth: number; hint: string };

const FILL = "var(--series-1)";

function Funnel({ steps, unit }: { steps: Step[]; unit: string }) {
  const base = Math.max(1, steps[0]?.value || 0);
  return (
    <ol className="grid gap-1.5" aria-label={steps.map((step) => `${step.label}: ${step.value}`).join(", ")}>
      {steps.map((step) => (
        <li key={step.key}>
          <Tooltip>
            <TooltipTrigger asChild>
              <div
                tabIndex={0}
                className="hover:bg-accent/60 focus-visible:bg-accent/60 grid grid-cols-[minmax(7.5rem,40%)_minmax(0,1fr)] items-center gap-3 rounded-md px-1 py-1 outline-none"
              >
                <span className={cn("text-muted-foreground truncate text-xs", step.depth === 1 && "ps-3", step.depth === 2 && "ps-6")} title={step.label}>
                  {step.depth > 0 && <span className="text-faint me-1" aria-hidden>↳</span>}
                  {step.label}
                </span>
                <span className="flex min-w-0 items-center gap-2">
                  <span
                    className="block h-4 shrink-0 rounded-e-[4px]"
                    style={{ width: `calc((100% - 5.75rem) * ${step.value / base})`, minWidth: step.value ? 3 : 0, background: FILL }}
                  />
                  <Num value={step.value} className="text-foreground text-xs font-medium" />
                  <Num value={step.value / base} kind="percent" className="text-[11px]" />
                </span>
              </div>
            </TooltipTrigger>
            <TooltipContent side="top" className="grid max-w-64 gap-0.5">
              <span className="font-medium tabular-nums">{compact(step.value)} {unit} · {percent(step.value / base)} of {steps[0].label.toLowerCase()}</span>
              <span className="opacity-80">{step.hint}</span>
            </TooltipContent>
          </Tooltip>
        </li>
      ))}
    </ol>
  );
}

function stepTable(steps: Step[], unit: string) {
  const base = Math.max(1, steps[0]?.value || 0);
  return <DataTable columns={["Step", unit, `Share of ${steps[0].label.toLowerCase()}`]} rows={steps.map((step) => [step.label, step.value, <Num value={step.value / base} kind="percent" />])} />;
}

function count(items: { key: string; count: number }[], key: string): number {
  return items.find((item) => item.key === key)?.count || 0;
}

function resolution(data: Impact): Step[] {
  const steps = data.funnels.resolution;
  return [
    { key: "questions", label: "Questions asked", value: count(steps, "questions"), depth: 0, hint: "Every question someone asked the assistant." },
    { key: "answered", label: "Answered from documents", value: count(steps, "answered"), depth: 1, hint: "Answered from documents the asker is allowed to read." },
    { key: "ai_resolved", label: "Solved, no ticket", value: count(steps, "ai_resolved"), depth: 2, hint: "Answered and never handed to the desk: the deflected tickets." },
    { key: "handoffs", label: "Became tickets", value: count(steps, "handoffs"), depth: 1, hint: "Handed to the service desk with the conversation attached." },
    { key: "desk_resolved", label: "Resolved by the desk", value: count(steps, "desk_resolved"), depth: 2, hint: "Handed-off tickets the desk has closed." },
  ];
}

function access(data: Impact): Step[] {
  const steps = data.funnels.access;
  return [
    { key: "requested", label: "Access requests", value: count(steps, "requested"), depth: 0, hint: "Every access request the assistant opened." },
    { key: "auto_approved", label: "Approved by policy", value: count(steps, "auto_approved"), depth: 1, hint: "Low-risk read access the catalog pre-approves, decided in seconds." },
    { key: "human_approved", label: "Approved by a person", value: count(steps, "human_approved"), depth: 1, hint: "Routed to the requester's manager or a security lead." },
    { key: "granted", label: "Access granted", value: count(steps, "granted"), depth: 0, hint: "Grants the connector actually set up." },
    { key: "auto_removed", label: "Removed at lease end", value: count(steps, "auto_removed"), depth: 1, hint: "Taken away by the lease timer, with no ticket and no reminder." },
  ];
}

function ResolutionFunnelPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="From question to resolution"
      why="Every question either ends with the assistant or becomes a ticket. The wider the solved bar, the less the desk has to do."
      empty={(data) => (data.resolution.questions ? null : "No questions in this window yet.")}
      table={(data) => stepTable(resolution(data), "Questions")}
    >
      {(data) => (
        <>
          <Funnel steps={resolution(data)} unit="questions" />
          <p className="text-faint text-[11px]">
            {percent(data.resolution.deflection_rate)} solved without a ticket over the {windowName(data)} · tickets resolved in a median{" "}
            {duration(data.resolution.tickets.resolve_seconds.median)}
          </p>
        </>
      )}
    </Pane>
  );
}

export function ResolutionFunnel({ className }: { className?: string }) {
  return (
    <Standalone>
      <ResolutionFunnelPane className={className} />
    </Standalone>
  );
}

function AccessFunnelPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="From request to removal"
      why="Access requests from asking to automatic removal. Policy approvals skip the wait; leases take access away without anyone remembering to."
      empty={(data) => (data.access.requests ? null : "No access requests in this window yet.")}
      table={(data) => (
        <div className="grid gap-4">
          {stepTable(access(data), "Requests")}
          <DataTable
            columns={["Risk · role", "Requests", "By policy", "Rate"]}
            rows={data.access.by_policy.map((row) => [row.key, row.requests, row.auto, <Num value={row.rate} kind="percent" />])}
          />
        </div>
      )}
    >
      {(data) => (
        <>
          <Funnel steps={access(data)} unit="requests" />
          <p className="text-faint text-[11px]">
            {percent(data.access.within_sla_rate)} decided within {data.assumptions.approval_sla_hours} h · {compact(data.access.denied)} denied ·{" "}
            {compact(data.access.expired)} expired unanswered
          </p>
        </>
      )}
    </Pane>
  );
}

export function AccessFunnel({ className }: { className?: string }) {
  return (
    <Standalone>
      <AccessFunnelPane className={className} />
    </Standalone>
  );
}
