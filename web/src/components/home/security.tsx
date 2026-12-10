import { ActionList, BarList, ChartCard, COLORS, TimeChart, timeTable } from "@/components/insights/charts";
import { useInsight, values, type Access, type Assistant } from "@/components/insights/data";
import { Num, TimeLeft } from "@/components/num";
import { level, risk } from "@/lib/numerals";
import { approvalCounts } from "@/lib/approvals";
import { useApprovals, useApprovalSla } from "@/pages/approvals";
import { Band, busy, Clear, Kpi, Loading, Pane, Rows, Strip } from "./frame";
import { approvalItems } from "./team";

const GUARDRAILS: Record<string, string> = {
  "secrets-redacted": "Secret redacted",
  "injection-stripped": "Injected instruction removed",
  "unsafe-answer-blocked": "Unsafe answer blocked",
  "unsupported-number-retried": "Invented number corrected",
  "number-unverified": "Unverified figure withheld",
  "copied-passage-retried": "Copied passage rewritten",
  "hollow-answer-retried": "Empty answer asked again",
  "declined-by-model": "Vague non-answer replaced",
};

export function SecurityHome() {
  const { data: approvals } = useApprovals();
  const { data: access } = useInsight<Access>("access", "7d");
  const { data: assistant } = useInsight<Assistant>("assistant", "7d");
  const sla = useApprovalSla();
  if (!approvals || !access || !sla) return <Loading />;
  const t = access.tiles;
  const urgent = approvals.filter((item) => item.escalated || risk(item.risk).rank === 3);
  const counts = approvalCounts(approvals);
  const escalated = counts.escalated;
  const boxed = t.active ? t.leased / t.active : null;
  const actions = [
    ...approvalItems(urgent, sla),
    ...access.overdue.map((row) => ({
      key: row.grant_id,
      tone: "bad" as const,
      title: `${row.requester_id} still holds ${row.role} on ${row.system}`,
      detail: "The lease ended but the grant is live: check the revoke workflow",
      when: <TimeLeft seconds={row.seconds_left} late="late" />,
      href: "#operations",
    })),
  ];
  const flow = [["issued", "issued", COLORS[0]], ["revoked", "revoked", COLORS[1]]].map(([key, label, color]) => ({ key, label, color, values: values(access.flow, key) }));
  const guardrails = assistant?.guardrails || [];
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi label="High-risk waiting" value={<Num value={counts.high} />} tone={counts.high ? "warn" : "good"} foot={<><Num value={escalated} plain /> escalated · {counts.routine} other risk</>} />
        <Kpi label="Standing grants" value={<Num value={t.permanent} />} tone={t.permanent ? "warn" : "good"} foot="live access with no end date" />
        <Kpi label="Late revocations" value={<Num value={t.overdue} />} tone={t.overdue ? "bad" : "good"} foot="lease over, grant still live" />
        <Kpi label="Time-boxed" value={<Num value={boxed} kind="percent" />} tone={level(boxed, { warn: 0.9, bad: 0.75, better: "up" })} foot={<>of <Num value={t.active} plain /> live grants</>} />
        {assistant && <Kpi label="Guardrails fired" value={<Num value={assistant.tiles.interventions} />} foot="secrets, injections, unsafe answers · 7 d" />}
      </Strip>
      <Band label="Needs your action" className="lg:grid-cols-12">
        <Pane className="lg:col-span-7" title="High-risk or escalated approvals, late revocations" count={actions.length} tone={access.overdue.length ? "bad" : actions.length ? "warn" : "good"} link={{ label: "Decide", href: "#approvals" }} about="Escalated and high-risk requests routed to security, then grants that outlived their lease.">
          {actions.length ? <ActionList items={actions.slice(0, 8)} empty="" /> : <Clear>No high-risk request waits and every lease ended on time.</Clear>}
        </Pane>
        <Pane className="lg:col-span-5" title="Policy exceptions" about="Where access or answers stepped outside the default rules, last 7 days." link={{ label: "Access insights", insights: ["access", "7d"] }}>
          <Rows
            rows={[
              { key: "escalated", label: "Requests escalated to security", value: <Num value={escalated} tone={escalated ? "warn" : undefined} /> },
              { key: "standing", label: "Standing grants", hint: "no lease, so nothing removes them", value: <Num value={t.permanent} tone={t.permanent ? "warn" : undefined} /> },
              { key: "late", label: "Revocations past their lease", value: <Num value={t.overdue} tone={t.overdue ? "bad" : "good"} /> },
              ...guardrails.slice(0, 4).map((item) => ({ key: item.key, label: GUARDRAILS[item.key] || item.key, value: <Num value={item.count} /> })),
            ]}
          />
        </Pane>
      </Band>
      {busy(flow) && (
        <Band label="Trends">
          <ChartCard title="Grants issued and revoked, per 6 hours" about="Issued follows approvals; revoked follows lease timers. The two should track each other." table={timeTable(access.flow.buckets, flow, "7d")}>
            <TimeChart buckets={access.flow.buckets} series={flow} range="7d" label="Grants issued and revoked" height={160} />
          </ChartCard>
        </Band>
      )}
      {(access.by_access.length > 0 || access.expiring.length > 0) && (
        <Band label="Detail" className="lg:grid-cols-2">
          {access.by_access.length > 0 && (
            <Pane title="Who holds what" count={t.active} about="Live grants by system and role. Write and admin at the top are the first place to look.">
              <BarList rows={access.by_access.map((item) => ({ key: item.key, label: item.key, values: [item.count] }))} segments={[{ key: "grants", label: "live grants", color: COLORS[0] }]} />
            </Pane>
          )}
          {access.expiring.length > 0 && (
            <Pane title="Leases ending within 24 hours" count={access.expiring.length} about="Removed automatically; renewals come back through approval.">
              <ActionList
                empty=""
                items={access.expiring.map((row) => ({ key: row.grant_id, tone: "" as const, title: `${row.requester_id} · ${row.role} on ${row.system}`, detail: "Removed automatically when the lease ends", when: <TimeLeft seconds={row.seconds_left} />, href: "#approvals" }))}
              />
            </Pane>
          )}
        </Band>
      )}
    </div>
  );
}
