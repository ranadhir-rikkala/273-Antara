import { ActionList, COLORS, SegmentedBar, type Part } from "@/components/insights/charts";
import { Delta, Num } from "@/components/num";
import { AdoptionTrend, BeforeAfter, DeflectionTrend, ImpactProvider, useImpact } from "@/components/panes";
import { KINDS, metric, shift, span, windowName, type Impact } from "@/components/panes/impact-data";
import { useSession } from "@/lib/session";
import { useApprovals, useApprovalSla } from "@/pages/approvals";
import { Band, Clear, Kpi, Loading, Pane, Rows, Strip } from "./frame";
import { approvalItems } from "./team";

const NAMES: Record<string, string> = {
  deflection_rate: "Questions solved without a ticket",
  time_to_access_seconds: "Median time to access",
  auto_approval_rate: "Requests approved by policy",
  within_sla_rate: "Requests decided within SLA",
  resolve_seconds: "Median ticket resolution",
  time_boxed_share: "Grants that expire on their own",
  standing_privileged: "Standing write or admin grants",
  weekly_active: "People using Antara each week",
  questions_per_active_user: "Questions per active person",
  hours_saved_per_week: "Hours saved per week",
};

const INK = "var(--background)";

function sources(data: Impact): Part[] {
  const { hours } = data.savings;
  return [
    { key: "tickets", label: "tickets avoided", value: hours.tickets, color: COLORS[0], ink: INK },
    { key: "approvals", label: "approvals by policy", value: hours.approvals, color: COLORS[1], ink: INK },
    { key: "provisioning", label: "access set up for people", value: hours.provisioning, color: COLORS[2], ink: INK },
  ];
}

function Board() {
  const { has } = useSession();
  const { data } = useImpact();
  const { data: approvals } = useApprovals();
  const sla = useApprovalSla();
  if (!data || !sla) return <Loading />;
  const worse = data.before_after.metrics.filter((item) => shift(item)?.tone === "bad");
  const mine = has("managers", "security-leads") ? approvals || [] : [];
  const actions = [
    ...approvalItems(mine, sla),
    ...worse.map((item) => ({
      key: item.key,
      tone: "warn" as const,
      title: `${NAMES[item.key] || item.key} got worse`,
      detail: `First week ${span(data.before_after.before)} against the last 7 days`,
      when: <Delta change={shift(item)} />,
      href: "#insights",
    })),
  ];
  const deflection = metric(data, "deflection_rate");
  const access = metric(data, "time_to_access_seconds");
  const active = metric(data, "weekly_active");
  const weekly = metric(data, "hours_saved_per_week");
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi label="Saved" value={<Num value={data.hero.money_saved} kind="money" />} foot={<>{windowName(data)} at <Num value={data.assumptions.hourly_cost} kind="money" plain /> an hour</>} />
        <Kpi label="Hours given back" value={<Num value={data.hero.hours_saved} kind="hours" />} foot={<><Num value={weekly?.after} kind="hours" plain /> a week now <Delta change={weekly ? shift(weekly) : null} className="text-[11px]" /></>} />
        <Kpi label="Solved without a ticket" value={<Num value={data.hero.deflection_rate} kind="percent" />} foot={<>last 7 days <Delta change={deflection ? shift(deflection) : null} className="text-[11px]" /></>} />
        <Kpi label="Median time to access" value={<Num value={data.hero.time_to_access_seconds} kind="duration" />} foot={<>last 7 days <Delta change={access ? shift(access) : null} className="text-[11px]" /></>} />
        <Kpi
          label="Weekly active"
          value={<><Num value={data.adoption.weekly_active} /><span className="text-faint text-lg font-normal"> / </span><Num value={data.adoption.people} plain /></>}
          foot={<><Num value={data.adoption.adoption_rate} kind="percent" plain /> of the <Num value={data.adoption.people} plain /> people in the directory · last 7 days <Delta change={active ? shift(active) : null} className="text-[11px]" /></>}
        />
      </Strip>
      <Band label="Needs your decision" className="lg:grid-cols-12">
        <Pane className="lg:col-span-7" title="Waiting on you, and what slipped" count={actions.length} tone={actions.length ? "warn" : "good"} about="Approvals routed to you, then any measure that is worse now than at the start of the window.">
          {actions.length ? <ActionList items={actions.slice(0, 6)} empty="" /> : <Clear>Nothing waits on you, and no measure got worse.</Clear>}
        </Pane>
        <Pane className="lg:col-span-5" title="Where the time comes from" about={`Hours saved in the ${windowName(data)}, valued at the hourly cost in the calculator.`} link={{ label: "Full impact", insights: ["impact"] }}>
          <SegmentedBar parts={sources(data)} unit="hours" />
          <Rows
            rows={[
              { key: "tickets", label: "Tickets never filed", value: <Num value={data.savings.tickets_avoided} /> },
              { key: "auto", label: "Approvals made by policy", value: <Num value={data.savings.auto_approvals} /> },
              { key: "provisioned", label: "Access set up for people", value: <Num value={data.savings.access_provisioned} /> },
              { key: "per", label: "Hours saved per week now", value: <Num value={weekly?.after} kind={KINDS.hours} /> },
            ]}
          />
        </Pane>
      </Band>
      <Band label="Trends" className="lg:grid-cols-2">
        <DeflectionTrend />
        <AdoptionTrend />
      </Band>
      <Band label="Detail">
        <BeforeAfter />
      </Band>
    </div>
  );
}

export function BusinessHome() {
  return (
    <ImpactProvider>
      <Board />
    </ImpactProvider>
  );
}
