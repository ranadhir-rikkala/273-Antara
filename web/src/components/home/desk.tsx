import { ActionList, BarList, ChartCard, Columns, COLORS, TimeChart, timeTable } from "@/components/insights/charts";
import { useInsight, values, type Desk, type Now } from "@/components/insights/data";
import { Num, TimeLeft } from "@/components/num";
import { level, remaining } from "@/lib/numerals";
import { Band, busy, Clear, Kpi, listTone, Loading, Pane, Rows, Strip } from "./frame";

const DUE_SOON = 4 * 3600;

function SolvedSplit({ split }: { split: Now["solved_without_ticket"] }) {
  return (
    <>
      <Num value={split.solved} plain /> solved · <Num value={split.handoffs} plain /> to the desk · <Num value={split.unresolved} plain /> unanswered, of <Num value={split.questions} plain /> questions in 7 days
    </>
  );
}

export function DeskHome() {
  const { data: desk } = useInsight<Desk>("desk", "7d");
  const { data: now } = useInsight<Now>("now", "7d");
  if (!desk) return <Loading />;
  const t = desk.tiles;
  const at = new Date(desk.generated_at).getTime();
  const flow = [["opened", "opened", COLORS[0]], ["resolved", "resolved", COLORS[1]]].map(([key, label, color]) => ({ key, label, color, values: values(desk.flow, key) }));
  const due = desk.attention.map((ticket) => {
    const left = (new Date(ticket.due_at).getTime() - at) / 1000;
    return {
      key: ticket.ticket_id,
      tone: listTone(ticket.overdue ? "bad" : remaining(left, DUE_SOON).tone === "warn" ? "warn" : "neutral"),
      title: ticket.title,
      detail: `${ticket.priority} priority · ${ticket.status === "IN_PROGRESS" ? "in progress" : "open"} · ${ticket.assignee_id || "unassigned"}`,
      when: <TimeLeft seconds={ticket.overdue ? Math.min(left, -1) : left} warnWithin={DUE_SOON} late="past SLA" />,
      href: "#desk",
    };
  });
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi label="Open tickets" value={<Num value={t.open} />} foot={<><Num value={t.opened} plain /> opened in the last 7 days</>} />
        <Kpi label="Past SLA" value={<Num value={t.overdue} />} tone={t.overdue ? "bad" : "good"} foot="high 4 h · medium 24 h · low 72 h" />
        <Kpi label="Unassigned" value={<Num value={t.unassigned} />} tone={t.unassigned ? "warn" : "good"} foot="waiting for someone to take them" />
        <Kpi label="Resolved within SLA" value={<Num value={t.within_sla_rate} kind="percent" />} tone={level(t.within_sla_rate, { warn: 0.9, bad: 0.75, better: "up" })} foot={<><Num value={t.resolved} plain /> resolved in the last 7 days</>} />
        {now && <Kpi label="Solved without a ticket" value={<Num value={now.solved_without_ticket.rate} kind="percent" />} foot={<SolvedSplit split={now.solved_without_ticket} />} />}
      </Strip>
      <Band label="Needs your action" className="lg:grid-cols-12">
        <Pane className="lg:col-span-7" title="Due next" count={t.open} tone={t.overdue ? "bad" : t.open ? "warn" : "good"} link={{ label: "Open the desk", href: "#desk" }} about="Open tickets by SLA deadline, late ones first.">
          {due.length ? <ActionList items={due.slice(0, 8)} empty="" /> : <Clear>The queue is empty.</Clear>}
        </Pane>
        <Pane className="lg:col-span-5" title="Response times" about="Last 7 days. p90 is the slowest one in ten." link={{ label: "Desk insights", insights: ["desk", "7d"] }}>
          <Rows
            rows={[
              { key: "first", label: "First reply", hint: <>p90 <Num value={desk.first_response_seconds.p90} kind="duration" plain /></>, value: <Num value={desk.first_response_seconds.median} kind="duration" /> },
              { key: "resolve", label: "Time to resolve", hint: <>p90 <Num value={desk.resolve_seconds.p90} kind="duration" plain /></>, value: <Num value={desk.resolve_seconds.median} kind="duration" /> },
              ...desk.by_priority.map((item) => ({ key: item.key, label: `Open at ${item.key} priority`, value: <Num value={item.count} tone={item.key === "high" && item.count ? "warn" : undefined} /> })),
            ]}
          />
        </Pane>
      </Band>
      {busy(flow) && (
        <Band label="Trends">
          <ChartCard title="Opened and resolved, per 6 hours" about="While opened stays above resolved, the queue grows." table={timeTable(desk.flow.buckets, flow, "7d")}>
            <TimeChart buckets={desk.flow.buckets} series={flow} range="7d" label="Tickets opened and resolved" height={160} />
          </ChartCard>
        </Band>
      )}
      {(t.open > 0 || desk.load.length > 0) && (
        <Band label="Detail" className="lg:grid-cols-2">
          {t.open > 0 && (
            <Pane title="Age of open tickets" about="Anything right of 1–3 d has likely missed its SLA.">
              <Columns rows={desk.ageing.map((item) => ({ key: item.key, label: item.key, value: item.count }))} unit="open" height={120} />
            </Pane>
          )}
          {desk.load.length > 0 && (
            <Pane title="Load by person" about="Open tickets each agent holds, beside what they resolved in the last 7 days. Resolved tickets nobody held are not counted.">
              <BarList rows={desk.load.map((row) => ({ key: row.key, label: row.key, values: [row.open, row.resolved] }))} segments={[{ key: "open", label: "open", color: COLORS[0] }, { key: "resolved", label: "resolved", color: COLORS[1] }]} />
            </Pane>
          )}
        </Band>
      )}
    </div>
  );
}
