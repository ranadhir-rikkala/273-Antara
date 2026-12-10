import { useState } from "react";
import { ActionList, BarList, ChartCard, COLORS, TimeChart, timeTable } from "@/components/insights/charts";
import { ago } from "@/components/insights/format";
import { useInsight, values, type Access, type Activity, type Approvals } from "@/components/insights/data";
import { Num, TimeLeft } from "@/components/num";
import { usePeopleNames } from "@/components/person";
import { askLine } from "@/lib/approvals";
import { useApprovalSla } from "@/pages/approvals";
import { Band, busy, Clear, Kpi, Loading, Pane, Strip } from "./frame";

export function AuditHome() {
  const [offset] = useState(() => -new Date().getTimezoneOffset());
  const { data: activity } = useInsight<Activity>("activity", "30d", `&tz=${offset}`);
  const { data: approvals } = useInsight<Approvals>("approvals", "30d");
  const { data: access } = useInsight<Access>("access", "30d");
  const sla = useApprovalSla();
  const nameOf = usePeopleNames();
  if (!activity || !approvals || !access || !sla) return <Loading />;
  const a = approvals.tiles;
  const slow = approvals.pending.filter((row) => row.waiting_seconds > sla);
  const gaps = [
    ...access.overdue.map((row) => ({
      key: row.grant_id,
      tone: "bad" as const,
      title: `${nameOf(row.requester_id)} still holds ${row.role} access to ${row.system}`,
      detail: "The lease ended but no revocation is on record yet",
      when: <TimeLeft seconds={row.seconds_left} />,
      href: "#insights",
    })),
    ...slow.map((row) => ({
      key: row.approval_id,
      tone: "warn" as const,
      title: askLine(nameOf(row.requester_id), row.role, row.system),
      detail: row.escalated ? "Escalated, still undecided past the approval SLA" : "Still undecided past the approval SLA",
      when: <TimeLeft seconds={sla - row.waiting_seconds} late="over SLA" />,
      href: "#insights",
    })),
  ];
  const volume = [{ key: "events", label: "audit events", color: COLORS[0], values: values(activity.volume, "events") }];
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi label="Audit events" value={<Num value={activity.tiles.events} />} foot={<><Num value={activity.tiles.actors} plain /> people and services · 30 d</>} />
        <Kpi label="Decisions on record" value={<Num value={a.decided} />} foot={<><Num value={a.requested} plain /> requests opened</>} />
        <Kpi label="Approved" value={<Num value={a.approval_rate} kind="percent" />} foot={<><Num value={a.escalation_rate} kind="percent" plain /> escalated to security</>} />
        <Kpi label="Expired unanswered" value={<Num value={a.expired} />} tone={a.expired ? "warn" : "good"} foot="closed with no decision" />
        <Kpi label="Late revocations" value={<Num value={access.tiles.overdue} />} tone={access.tiles.overdue ? "bad" : "good"} foot={<><Num value={access.tiles.revoked} plain /> revoked on time · 30 d</>} />
      </Strip>
      <Band label="Needs your attention" className="lg:grid-cols-12">
        <Pane className="lg:col-span-7" title="Evidence gaps" count={gaps.length} tone={access.overdue.length ? "bad" : gaps.length ? "warn" : "good"} about="Grants that outlived their lease and requests left undecided past the SLA.">
          {gaps.length ? <ActionList items={gaps.slice(0, 8)} empty="" /> : <Clear>Every decision and every revocation is on record and on time.</Clear>}
        </Pane>
        <Pane className="lg:col-span-5" title="Who decided" about="Approvals and denials by approver, last 30 days. Self-approval is refused by the API." link={{ label: "Approvals insights", insights: ["approvals", "30d"] }}>
          {approvals.approvers.length ? (
            <BarList rows={approvals.approvers.map((row) => ({ key: row.key, label: nameOf(row.key), values: [row.approved, row.denied] }))} segments={[{ key: "approved", label: "approved", color: COLORS[0] }, { key: "denied", label: "denied", color: COLORS[1] }]} />
          ) : (
            <Clear>No one decided anything in the last 30 days.</Clear>
          )}
        </Pane>
      </Band>
      {busy(volume) && (
        <Band label="Trends">
          <ChartCard title="Audit events per day" about="Searches, guardrails, tool runs, approvals and revocations written to the audit log." table={timeTable(activity.volume.buckets, volume, "30d")}>
            <TimeChart buckets={activity.volume.buckets} series={volume} range="30d" stacked label="Audit events per day" height={160} />
          </ChartCard>
        </Band>
      )}
      {(activity.ops_events.length > 0 || activity.actions.length > 0) && (
        <Band label="Detail" className="lg:grid-cols-2">
          {activity.actions.length > 0 && (
            <Pane title="Most common actions" about="The audit actions behind the trail." link={{ label: "Audit log", insights: ["activity", "30d"] }}>
              <BarList rows={activity.actions.map((item) => ({ key: item.key, label: item.label || item.key, values: [item.count] }))} segments={[{ key: "events", label: "events", color: COLORS[0] }]} />
            </Pane>
          )}
          {activity.ops_events.length > 0 && (
            <Pane title="Operator log" about="Chaos drills and maintenance, newest first.">
              <ActionList
                empty=""
                items={activity.ops_events.slice(0, 6).map((row, index) => ({ key: `${row.at}-${index}`, tone: row.kind.startsWith("chaos.") ? ("warn" as const) : ("" as const), title: row.kind, detail: `by ${row.actor}`, when: ago(row.at) }))}
              />
            </Pane>
          )}
        </Band>
      )}
    </div>
  );
}
