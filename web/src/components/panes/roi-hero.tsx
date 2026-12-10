import { COLORS, partsTable, SegmentedBar, type Part } from "@/components/insights/charts";
import { duration, percent } from "@/components/insights/format";
import { Num } from "@/components/num";
import type { ReactNode } from "react";
import { Change, Pane, Standalone } from "./impact";
import { hours, KINDS, metric, money, shown, span, windowName, type Impact, type Metric } from "./impact-data";

const INK = "var(--background)";

function sources(data: Impact): Part[] {
  const { hours: split } = data.savings;
  return [
    { key: "tickets", label: "tickets avoided", value: split.tickets, color: COLORS[0], ink: INK },
    { key: "approvals", label: "approvals by policy", value: split.approvals, color: COLORS[1], ink: INK },
    { key: "provisioning", label: "access set up for people", value: split.provisioning, color: COLORS[2], ink: INK },
  ];
}

function Figure({ label, value, item, was }: { label: string; value: ReactNode; item: Metric | undefined; was: string }) {
  return (
    <div className="bg-card/60 flex min-w-0 flex-col gap-1 rounded-xl border px-3.5 py-3">
      <dt className="text-muted-foreground min-h-8 text-xs leading-4 text-balance">{label}</dt>
      <dd className="text-3xl font-semibold tracking-tight">{value}</dd>
      <dd className="text-faint flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
        <Change item={item} />
        {item && <span>{was}</span>}
      </dd>
    </div>
  );
}

function Hero({ data }: { data: Impact }) {
  const { hero, assumptions } = data;
  const weekly = metric(data, "hours_saved_per_week");
  const deflection = metric(data, "deflection_rate");
  const access = metric(data, "time_to_access_seconds");
  return (
    <div className="grid items-end gap-6 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div className="min-w-0">
        <div className="text-muted-foreground text-xs">Saved in the {windowName(data)} · {span(data.period)}</div>
        <div className="mt-1.5 text-5xl leading-none font-semibold tracking-tight md:text-6xl"><Num value={hero.money_saved} kind="money" /></div>
        <p className="text-muted-foreground mt-2.5 text-sm">
          {hours(hero.hours_saved)} of desk, approval and access work at {money(assumptions.hourly_cost)} an hour
        </p>
        <div className="mt-4">
          <SegmentedBar parts={sources(data)} unit="hours" />
        </div>
      </div>
      <dl className="grid gap-3 sm:grid-cols-3">
        <Figure
          label="Hours saved per week now"
          value={<Num value={weekly?.after} kind={KINDS.hours} />}
          item={weekly}
          was={`was ${shown(weekly?.before ?? null, "hours")} in the first week`}
        />
        <Figure
          label="Solved without a ticket · last 7 days"
          value={<Num value={hero.deflection_rate} kind="percent" />}
          item={deflection}
          was={`was ${percent(deflection?.before)} in the first week`}
        />
        <Figure
          label="Median time to access · last 7 days"
          value={<Num value={hero.time_to_access_seconds} kind="duration" />}
          item={access}
          was={`was ${duration(access?.before)} in the first week`}
        />
      </dl>
    </div>
  );
}

function RoiHeroPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="Return on Antara"
      why="Hours and dollars the assistant, policy approvals and automatic provisioning gave back, valued with the assumptions in the calculator."
      empty={(data) => (data.resolution.questions || data.access.requests ? null : "No questions or access requests in this window yet.")}
      table={(data) => partsTable(sources(data), "Hours")}
    >
      {(data) => <Hero data={data} />}
    </Pane>
  );
}

export function RoiHero({ className }: { className?: string }) {
  return (
    <Standalone>
      <RoiHeroPane className={className} />
    </Standalone>
  );
}
