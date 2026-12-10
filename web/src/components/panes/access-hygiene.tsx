import type { ReactNode } from "react";
import { DataTable, Meter } from "@/components/insights/charts";
import { compact, duration, percent } from "@/components/insights/format";
import { Num } from "@/components/num";
import { Change, Pane, Standalone } from "./impact";
import { metric, span, type Impact } from "./impact-data";

function Figure({ label, value, children }: { label: string; value: ReactNode; children?: ReactNode }) {
  return (
    <div className="bg-card/60 flex min-w-0 flex-col gap-0.5 rounded-xl border px-3.5 py-3">
      <dt className="text-muted-foreground text-xs leading-4 text-balance">{label}</dt>
      <dd className="text-2xl font-semibold tracking-tight tabular-nums">{value}</dd>
      {children && <dd className="text-faint flex flex-wrap items-center gap-x-2 text-[11px]">{children}</dd>}
    </div>
  );
}

function Hygiene({ data }: { data: Impact }) {
  const { hygiene } = data;
  return (
    <>
      <Meter value={hygiene.time_boxed_share} label="Grants issued with an end date" />
      <dl className="grid gap-3 sm:grid-cols-2">
        <Figure label="Standing write or admin grants" value={<><Num value={hygiene.standing_privileged_start} plain className="text-muted-foreground" /> <span className="text-faint text-lg">→</span> <Num value={hygiene.standing_privileged_end} tone={hygiene.standing_privileged_end > hygiene.standing_privileged_start ? "bad" : hygiene.standing_privileged_end < hygiene.standing_privileged_start ? "good" : undefined} /></>}>
          <Change item={metric(data, "standing_privileged")} />
          <span>{span(data.period)}</span>
        </Figure>
        <Figure label="Removed automatically" value={<Num value={hygiene.auto_removed} />}>
          <span>{compact(hygiene.removed_early)} more given back early by their holder</span>
        </Figure>
        <Figure label="Grants issued" value={<Num value={hygiene.issued} />}>
          <span>{percent(hygiene.time_boxed_share)} with a lease</span>
        </Figure>
        <Figure label="Average time access stays" value={<Num value={hygiene.mean_lifetime_seconds} kind="duration" />}>
          <span>from grant to removal</span>
        </Figure>
      </dl>
    </>
  );
}

function AccessHygienePane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="Access hygiene"
      why="Auditors ask who holds standing privileged access and for how long. Leases and the access review shrink both without extra work."
      empty={(data) => (data.hygiene.issued || data.hygiene.standing_privileged_start ? null : "No access was granted in this window yet.")}
      table={(data) => (
        <DataTable
          columns={["Measure", "Value"]}
          rows={[
            ["Grants issued", data.hygiene.issued],
            ["Issued with an end date", percent(data.hygiene.time_boxed_share)],
            ["Standing write or admin grants at the start", data.hygiene.standing_privileged_start],
            ["Standing write or admin grants now", data.hygiene.standing_privileged_end],
            ["Removed automatically", data.hygiene.auto_removed],
            ["Given back early", data.hygiene.removed_early],
            ["Average time access stays", duration(data.hygiene.mean_lifetime_seconds)],
          ]}
        />
      )}
    >
      {(data) => <Hygiene data={data} />}
    </Pane>
  );
}

export function AccessHygiene({ className }: { className?: string }) {
  return (
    <Standalone>
      <AccessHygienePane className={className} />
    </Standalone>
  );
}
