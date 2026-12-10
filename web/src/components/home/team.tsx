import { ActionList, COLORS, TimeChart, timeTable, ChartCard } from "@/components/insights/charts";
import { useInsight, values, type Approvals } from "@/components/insights/data";
import { Num, RiskMark, TimeLeft } from "@/components/num";
import { api } from "@/lib/api";
import { remaining, risk } from "@/lib/numerals";
import { usePolled, useSession } from "@/lib/session";
import { askLine, slaHours } from "@/lib/approvals";
import { APPROVAL_SLA_SECONDS, useApprovals, useApprovalSla, Waited, waitedSeconds, type Approval } from "@/pages/approvals";
import { Band, busy, Clear, Kpi, listTone, Loading, Pane, Rows, secondsUntil, Strip, WEEK } from "./frame";

type Person = { user_id: string; display_name: string; title: string; manager_id: string | null; active: boolean };
type PersonAccess = {
  person: { user_id: string; display_name: string; title: string };
  grants: { grant_id: string; system: string; role: string; risk: string | null; expires_at: string | null }[];
};

export function useDirectory() {
  return usePolled(() => api<{ people: Person[] }>("/directory"));
}

function useTeamAccess(reports: Person[]) {
  const ids = reports.map((person) => person.user_id).join(",");
  return usePolled(
    reports.length
      ? () => Promise.all(reports.map((person) => api<PersonAccess>(`/access/people/${encodeURIComponent(person.user_id)}`).catch(() => null)))
      : null,
    [ids],
  );
}

export function approvalItems(items: Approval[], sla = APPROVAL_SLA_SECONDS) {
  return [...items]
    .sort((a, b) => (waitedSeconds(b.created_at) ?? 0) - (waitedSeconds(a.created_at) ?? 0))
    .map((item) => {
      const waited = waitedSeconds(item.created_at);
      const deadline = remaining(waited == null ? null : sla - waited, sla / 4);
      return {
        key: item.approval_id,
        tone: listTone(item.escalated || risk(item.risk).rank === 3 ? (deadline.tone === "good" ? "warn" : deadline.tone) : deadline.tone),
        title: askLine(item.requester?.name || item.requester_id, item.role, item.target || item.system),
        detail: [risk(item.risk).rank ? risk(item.risk).label : null, item.escalated ? "escalated" : null, item.reason || "no reason given"].filter(Boolean).join(" · "),
        when: <Waited created={item.created_at} />,
        href: "#approvals",
      };
    });
}

export function oldestWait(items: Approval[]): number | null {
  const waits = items.map((item) => waitedSeconds(item.created_at)).filter((value): value is number => value != null);
  return waits.length ? Math.max(...waits) : null;
}

export function TeamHome() {
  const { identity } = useSession();
  const { data: approvals } = useApprovals();
  const { data: directory } = useDirectory();
  const reports = (directory?.people || []).filter((person) => person.manager_id === identity?.user && person.active);
  const { data: team } = useTeamAccess(reports);
  const { data: company } = useInsight<Approvals>("approvals", "7d");
  const sla = useApprovalSla();
  if (!approvals || !directory || !sla) return <Loading />;
  const oldest = oldestWait(approvals);
  const late = approvals.filter((item) => (waitedSeconds(item.created_at) ?? 0) > sla).length;
  const rows = (team || []).filter((row): row is PersonAccess => row !== null);
  const grants = rows.flatMap((row) => row.grants);
  const risky = grants.filter((grant) => risk(grant.risk).rank === 3).length;
  const ending = grants.filter((grant) => (secondsUntil(grant.expires_at) ?? Infinity) < WEEK).length;
  const decided = company ? [["approved", "approved", COLORS[0]], ["denied", "denied", COLORS[1]], ["expired", "expired unanswered", COLORS[2]]].map(([key, label, color]) => ({ key, label, color, values: values(company.decisions, key) })) : [];
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi label="Waiting for you" value={<Num value={approvals.length} />} tone={approvals.length ? "warn" : "good"} foot={<><Num value={late} tone={late ? "bad" : undefined} plain={!late} /> past the {slaHours(sla)} SLA</>} />
        <Kpi label="Oldest wait" value={<Num value={oldest} kind="duration" />} tone={oldest == null ? "neutral" : remaining(sla - oldest, sla / 4).tone} foot={`decide within ${slaHours(sla)}`} />
        <Kpi label="Your team" value={<Num value={reports.length} />} foot="direct reports" />
        <Kpi label="Team access" value={<Num value={grants.length} />} foot={<><Num value={risky} tone={risky ? "bad" : undefined} plain={!risky} /> high risk</>} />
        <Kpi label="Team access ending" value={<Num value={ending} />} foot="within 7 days" />
      </Strip>
      <Band label="Needs your action" className="lg:grid-cols-12">
        <Pane className="lg:col-span-7" title="Approvals waiting for you" count={approvals.length} tone={late ? "bad" : approvals.length ? "warn" : "good"} link={{ label: "Decide", href: "#approvals" }} about="Oldest first. The clock turns amber in the last hour and orange once the SLA has passed.">
          {approvals.length ? <ActionList items={approvalItems(approvals, sla).slice(0, 6)} empty="" /> : <Clear>Nothing is waiting for you.</Clear>}
        </Pane>
        {company && (
          <Pane className="lg:col-span-5" title="Decision speed" about="Every approver in the company, last 7 days." link={{ label: "Approvals insights", insights: ["approvals", "7d"] }}>
            <Rows
              rows={[
                { key: "median", label: "Median time to decide", value: <Num value={company.decision_seconds.median} kind="duration" tone={remaining(company.decision_seconds.median == null ? null : sla - company.decision_seconds.median, sla / 4).tone} /> },
                { key: "p90", label: "Slowest 10% take", value: <Num value={company.decision_seconds.p90} kind="duration" /> },
                { key: "rate", label: "Approved", value: <Num value={company.tiles.approval_rate} kind="percent" />, hint: <><Num value={company.tiles.decided} plain /> decided</> },
                { key: "expired", label: "Expired with no answer", value: <Num value={company.tiles.expired} tone={company.tiles.expired ? "warn" : undefined} /> },
              ]}
            />
          </Pane>
        )}
      </Band>
      {company && busy(decided) && (
        <Band label="Trends">
          <ChartCard title="Decisions per 6 hours" about="Approved, denied and expired, company-wide over the last 7 days." table={timeTable(company.decisions.buckets, decided, "7d", true)}>
            <TimeChart buckets={company.decisions.buckets} series={decided} range="7d" stacked label="Approval decisions" height={160} />
          </ChartCard>
        </Band>
      )}
      {rows.length > 0 && (
        <Band label="Detail">
          <Pane title="Your team's access" count={grants.length} link={{ label: "People", href: "#people" }} about="What each direct report holds now, with the riskiest grant and the next lease to end.">
            <div className="-mx-1 overflow-x-auto px-1">
              <table className="w-full text-sm">
                <thead className="text-faint text-xs">
                  <tr>
                    <th scope="col" className="pb-2 text-start font-normal">Person</th>
                    <th scope="col" className="pb-2 ps-3 text-end font-normal">Live grants</th>
                    <th scope="col" className="pb-2 ps-3 text-end font-normal">Riskiest</th>
                    <th scope="col" className="pb-2 ps-3 text-end font-normal">Next to end</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => {
                    const top = [...row.grants].sort((a, b) => risk(b.risk).rank - risk(a.risk).rank)[0];
                    const next = row.grants.map((grant) => secondsUntil(grant.expires_at)).filter((value): value is number => value != null).sort((a, b) => a - b)[0];
                    return (
                      <tr key={row.person.user_id} className="border-t">
                        <td className="py-2">
                          <span className="block">{row.person.display_name}</span>
                          <span className="text-faint block text-xs">{row.person.title}</span>
                        </td>
                        <td className="py-2 ps-3 text-end"><Num value={row.grants.length} /></td>
                        <td className="py-2 ps-3 text-end">{top ? <RiskMark level={top.risk} short /> : <span className="text-faint text-xs">none</span>}</td>
                        <td className="py-2 ps-3 text-end">{next != null ? <TimeLeft seconds={next} warnWithin={2 * 86400} late="over" /> : <span className="text-faint text-xs">–</span>}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Pane>
        </Band>
      )}
    </div>
  );
}
