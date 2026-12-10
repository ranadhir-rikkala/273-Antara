import { ActivityIcon, BookOpenIcon, BotIcon, CircleDollarSignIcon, HeadsetIcon, InboxIcon, KeyRoundIcon, LayoutDashboardIcon, SirenIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import {
  ActionList, BarList, ChartCard, COLORS, Columns, DataTable, Heatmap, heatTable, Meter, MUTED, partsTable, SegmentedBar, StatTile, TimeChart, timeTable,
  type Line, type Part,
} from "@/components/insights/charts";
import {
  useInsight, values, type Access, type Activity, type Approvals, type Assistant, type Count, type Desk, type Incidents, type Knowledge,
  type Overview, type Range, type SeriesData,
} from "@/components/insights/data";
import { ago, compact, duration, percent, relative as from, stamp, until } from "@/components/insights/format";
import { Num } from "@/components/num";
import { relative } from "@/lib/numerals";
import { Empty, ErrorText, Filter, Page, PageHeader } from "@/components/page";
import { IMPACT_GROUPS } from "@/components/panes";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { readable, ROLE_NAMES } from "@/lib/antara";
import { askLine } from "@/lib/approvals";
import { usePeopleNames } from "@/components/person";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { ExecutiveHome } from "@/pages/home-executive";

const INSIGHT_GROUPS = ["managers", "operators", "security-leads", "service-desk"];
const AUDIT_TABS = ["approvals", "access", "activity"];
export { ChartNoAxesCombinedIcon as InsightsIcon } from "lucide-react";

const RANGES: [Range, string][] = [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]];
const PER: Record<Range, string> = { "24h": "per hour", "7d": "per 6 hours", "30d": "per day" };
const SPAN: Record<Range, string> = { "24h": "24 hours", "7d": "7 days", "30d": "30 days" };
const [S1, S2, S3, S4] = COLORS;
const DARK_INK = "#0b0b0b";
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
const TOOLS: Record<string, string> = { request_access: "Request access", create_ticket: "Create ticket", get_ticket_status: "Ticket status" };
const FAMILIES: Record<string, string> = {
  agent: "Assistant searches",
  harness: "Answer outcomes and guardrails",
  tool: "Tool actions",
  approval: "Approval lifecycle",
  access: "Access revocations",
  document: "Document lifecycle",
};
const IMPACT_TAB = { key: "impact", label: "Business impact", icon: CircleDollarSignIcon };
const TABS: { key: string; label: string; icon: typeof BotIcon }[] = [
  { key: "overview", label: "Overview", icon: LayoutDashboardIcon },
  { key: "assistant", label: "Assistant", icon: BotIcon },
  { key: "desk", label: "Service desk", icon: HeadsetIcon },
  { key: "approvals", label: "Approvals", icon: InboxIcon },
  { key: "access", label: "Access", icon: KeyRoundIcon },
  { key: "incidents", label: "Incidents", icon: SirenIcon },
  { key: "knowledge", label: "Knowledge", icon: BookOpenIcon },
  { key: "activity", label: "Activity", icon: ActivityIcon },
];
const WHEN: Record<string, string> = { ticket: "due", grant: "lease ends", approval: "asked", incident: "opened", document: "since" };

function remembered<T extends string>(key: string, fallback: T, allowed: readonly string[]): T {
  try {
    const saved = sessionStorage.getItem(key);
    return saved && allowed.includes(saved) ? (saved as T) : fallback;
  } catch {
    return fallback;
  }
}

function remember(key: string, value: string) {
  try {
    sessionStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
}

export function InsightsPage() {
  const { has } = useSession();
  const operational = has(...INSIGHT_GROUPS);
  const evidence = has("auditors") ? TABS.filter((item) => AUDIT_TABS.includes(item.key)) : [];
  const tabs = [...(has(...IMPACT_GROUPS) ? [IMPACT_TAB] : []), ...(operational ? TABS : evidence)];
  const [range, setRange] = useState<Range>(() => remembered("antara.insights.window", "24h", RANGES.map(([key]) => key)));
  const [chosen, setTab] = useState(() => remembered<string>("antara.insights.tab", tabs[0]?.key || "overview", tabs.map((item) => item.key)));
  const tab = tabs.some((item) => item.key === chosen) ? chosen : tabs[0]?.key;
  if (!tabs.length) {
    return (
      <Page>
        <Empty title="Insights are for managers, operators, security leads and the service desk">Switch to carol, dave, erin or sam to see them.</Empty>
      </Page>
    );
  }
  return (
    <Page className="insights-root max-w-7xl">
      <PageHeader eyebrow="Teams" title="Insights">
        <span className="text-muted-foreground hidden items-center gap-2 text-xs sm:flex">
          <i className="live-dot bg-signal size-2 rounded-full" aria-hidden />
          Live · refreshes every {tab === IMPACT_TAB.key ? 30 : 5} s
        </span>
        {tab !== IMPACT_TAB.key && <Filter value={range} onChange={(next) => (setRange(next), remember("antara.insights.window", next))} options={RANGES} />}
      </PageHeader>
      <Tabs value={tab} onValueChange={(next) => (setTab(next), remember("antara.insights.tab", next))}>
        <div className="-mx-1 mb-4 overflow-x-auto px-1 pb-1">
          <TabsList className="h-10 rounded-full p-1">
            {tabs.map((item) => (
              <TabsTrigger key={item.key} className="rounded-full px-3.5" value={item.key}>
                <item.icon /> {item.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        <TabsContent value="impact"><ExecutiveHome embedded /></TabsContent>
        <TabsContent value="overview"><OverviewTab range={range} /></TabsContent>
        <TabsContent value="assistant"><AssistantTab range={range} /></TabsContent>
        <TabsContent value="desk"><DeskTab range={range} /></TabsContent>
        <TabsContent value="approvals"><ApprovalsTab range={range} /></TabsContent>
        <TabsContent value="access"><AccessTab range={range} /></TabsContent>
        <TabsContent value="incidents"><IncidentsTab range={range} /></TabsContent>
        <TabsContent value="knowledge"><KnowledgeTab range={range} /></TabsContent>
        <TabsContent value="activity"><ActivityTab range={range} /></TabsContent>
      </Tabs>
    </Page>
  );
}

function Frame({ data, stale, error, children }: { data: { generated_at: string } | null; stale: boolean; error: string | null; children: ReactNode }) {
  if (!data) {
    return (
      <div className="grid gap-3">
        <ErrorText>{error}</ErrorText>
        {!error && <div className="text-muted-foreground rounded-2xl border border-dashed py-16 text-center text-sm">Reading the database…</div>}
      </div>
    );
  }
  return (
    <div className={cn("grid gap-4 transition-opacity duration-300", stale && "opacity-60")} aria-busy={stale}>
      <ErrorText>{error}</ErrorText>
      {children}
      <p className="text-faint text-xs">Read from Postgres at {stamp(data.generated_at)}. Nothing here leaves the network.</p>
    </div>
  );
}

function Tiles({ children }: { children: ReactNode }) {
  return <div className="bg-border grid gap-px overflow-hidden rounded-2xl border sm:grid-cols-2 lg:grid-cols-4">{children}</div>;
}

function Pair({ children }: { children: ReactNode }) {
  return <div className="grid items-start gap-4 lg:grid-cols-2">{children}</div>;
}

function Panel({ title, about, children, className }: { title: string; about: string; children: ReactNode; className?: string }) {
  return (
    <section className={cn("min-w-0", className)}>
      <h2 className="text-sm font-medium">{title}</h2>
      <p className="text-muted-foreground mt-0.5 mb-2.5 text-xs">{about}</p>
      {children}
    </section>
  );
}

function lines(data: SeriesData, items: [string, string, string][]): Line[] {
  return items.map(([key, label, color]) => ({ key, label, color, values: values(data, key) }));
}

function counts(items: Count[], label = (key: string) => key) {
  return items.map((item) => ({ key: item.key, label: item.label || label(item.key), values: [item.count] }));
}

function countTable(items: Count[], unit: string, label = (key: string) => key) {
  return <DataTable columns={["Name", unit]} rows={items.map((item) => [item.label || label(item.key), item.count])} />;
}

function OverviewTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Overview>("overview", range);
  const t = data?.tiles;
  const trend = data ? values(data.trend, "answers") : [];
  const health: [string, number | null][] = t
    ? [
        ["Answers grounded in permitted documents", t.grounded_rate],
        ["Answers served from the cache", t.cache_hit_rate],
        ["Open tickets still inside their SLA", t.tickets_open ? 1 - t.tickets_overdue / t.tickets_open : null],
        ["Documents ready to search", t.documents_total ? t.documents_ready / t.documents_total : null],
        ["Passages of ready documents embedded", t.embedding_coverage],
      ]
    : [];
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Answers served" value={<Num value={t.answers} />} delta={relative(t.answers_change, "neither", t.answers_previous)} sub={`vs ${compact(t.answers_previous)} the ${SPAN[range]} before`} trend={trend} />
            <StatTile label="Grounded in documents" value={<Num value={t.grounded_rate} kind="percent" />} sub="answered from permitted sources" />
            <StatTile label="Served from the answer cache" value={<Num value={t.cache_hit_rate} kind="percent" />} sub="answers that needed no new search" />
            <StatTile label="Documents ready" value={<Num value={t.documents_ready} />} sub={`of ${t.documents_total} · ${percent(t.embedding_coverage)} of passages embedded`} />
            <StatTile label="Open tickets" value={<Num value={t.tickets_open} />} tone={t.tickets_overdue ? "bad" : ""} sub={`${t.tickets_overdue} past SLA · ${t.tickets_unassigned} unassigned`} />
            <StatTile label="Pending approvals" value={<Num value={t.approvals_pending} />} tone={t.approvals_escalated ? "warn" : ""} sub={`${t.approvals_escalated} escalated`} />
            <StatTile label="Open incidents" value={<Num value={t.incidents_open} />} tone={t.incidents_open ? "warn" : ""} sub={`${t.incident_reports_open} reports folded in`} />
            <StatTile label="Live access grants" value={<Num value={t.grants_active} />} tone={t.grants_overdue ? "bad" : ""} sub={`${t.grants_expiring} end within 24 h · ${t.grants_overdue} late`} />
          </Tiles>
          <div className="grid items-start gap-4 lg:grid-cols-5">
            <div className="grid gap-4 lg:col-span-3">
              <ChartCard
                title={`Answers ${PER[range]}`}
                about="Questions the assistant finished, whatever the outcome. The shape shows when people lean on it."
                table={timeTable(data.trend.buckets, [{ key: "answers", label: "answers", color: S1, values: trend }], range)}
              >
                <TimeChart buckets={data.trend.buckets} series={[{ key: "answers", label: "answers", color: S1, values: trend }]} range={range} stacked label={`Answers ${PER[range]}`} />
              </ChartCard>
              <ChartCard
                title="Health ratios"
                about="Each bar is one share against its own whole. Low grounding means missing documents; low coverage means the reconciler has work."
                table={<DataTable columns={["Ratio", "Share"]} rows={health.map(([label, value]) => [label, <Num value={value} kind="percent" />])} />}
              >
                <div className="grid gap-3.5">
                  {health.map(([label, value]) => <Meter key={label} label={label} value={value} />)}
                </div>
              </ChartCard>
            </div>
            <Panel className="lg:col-span-2" title="Needs attention" about="Late revocations, tickets past SLA, escalations, open incidents and documents the reconciler should repair.">
              <ActionList
                empty="Nothing needs attention right now."
                items={data.attention.map((item, index) => ({ key: `${item.kind}-${index}`, tone: item.tone, title: item.title, detail: item.detail, when: `${WHEN[item.kind] || ""} ${from(item.at)}`.trim(), href: item.href }))}
              />
            </Panel>
          </div>
        </>
      )}
    </Frame>
  );
}

function AssistantTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Assistant>("assistant", range);
  const t = data?.tiles;
  const outcomeLines = data ? lines(data.outcomes, [["answered", "answered from sources", S1], ["refused", "refused, nothing matched", S2], ["blocked", "blocked as unsafe", S3]]) : [];
  const searchLines = data ? lines(data.searches, [["searches", "vector searches", S1]]) : [];
  const toolRows = (data?.tools || []).map((tool) => ({
    key: tool.tool,
    label: TOOLS[tool.tool] || tool.tool,
    values: [tool.completed, tool.runs - tool.completed],
    note: `median ${duration(tool.median_seconds)} to complete`,
  }));
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Questions answered" value={<Num value={t.questions} />} sub={`${compact(t.searches)} vector searches`} />
            <StatTile label="Grounded in documents" value={<Num value={t.grounded_rate} kind="percent" />} sub={`${t.refused} refused · ${t.blocked} blocked`} />
            <StatTile label="Served from the answer cache" value={<Num value={t.cache_hit_rate} kind="percent" />} sub={`${t.cache_served} in this window · ${compact(t.cache_hits_lifetime)} hits all time`} />
            <StatTile label="Handed to the service desk" value={<Num value={t.handoffs} />} sub={`${percent(t.handoff_rate)} of questions`} />
          </Tiles>
          <Pair>
            <ChartCard title={`Questions by outcome, ${PER[range]}`} about="Each run ends answered from sources, refused because nothing the asker may read matched, or blocked. A growing refused band is a knowledge gap." table={timeTable(data.outcomes.buckets, outcomeLines, range, true)}>
              <TimeChart buckets={data.outcomes.buckets} series={outcomeLines} range={range} stacked label="Questions by outcome" />
            </ChartCard>
            <ChartCard title={`Vector searches, ${PER[range]}`} about="pgvector similarity searches, filtered by the asker's groups. Questions above this count came from the semantic cache instead." table={timeTable(data.searches.buckets, searchLines, range)}>
              <TimeChart buckets={data.searches.buckets} series={searchLines} range={range} label="Vector searches" />
            </ChartCard>
            <ChartCard title="Guardrail interventions" about={`The harness, not the prompt, stepped in ${compact(t.interventions)} times: each bar counts runs where a check fired.`} table={countTable(data.guardrails, "runs", (key) => GUARDRAILS[key] || key)}>
              <BarList rows={counts(data.guardrails, (key) => GUARDRAILS[key] || key)} segments={[{ key: "runs", label: "runs", color: S1 }]} empty="No guardrail had to step in." />
            </ChartCard>
            <ChartCard
              title="Tool actions"
              about="Side-effecting tools the assistant ran. Each idempotency key takes effect once (effectively-once), so retries never double-book."
              table={<DataTable columns={["Tool", "Runs", "Completed", "Median time"]} rows={data.tools.map((tool) => [TOOLS[tool.tool] || tool.tool, tool.runs, tool.completed, <Num value={tool.median_seconds} kind="duration" />])} />}
            >
              <BarList rows={toolRows} segments={[{ key: "completed", label: "completed", color: S1 }, { key: "waiting", label: "not completed", color: S2 }]} empty="No tool ran in this window." />
            </ChartCard>
          </Pair>
          <ChartCard title="Who asks" about="Searches by person. Heavy users are good candidates for better documents in their area." table={countTable(data.askers, "searches")}>
            <BarList rows={counts(data.askers)} segments={[{ key: "searches", label: "searches", color: S1 }]} />
          </ChartCard>
        </>
      )}
    </Frame>
  );
}

function DeskTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Desk>("desk", range);
  const t = data?.tiles;
  const flowLines = data ? lines(data.flow, [["opened", "opened", S1], ["resolved", "resolved", S2]]) : [];
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Open tickets" value={<Num value={t.open} />} sub={`${t.unassigned} unassigned`} />
            <StatTile label="Past SLA" value={<Num value={t.overdue} />} tone={t.overdue ? "bad" : "good"} sub="high 4 h · medium 24 h · low 72 h" />
            <StatTile label="Opened" value={<Num value={t.opened} />} sub={`${t.handoffs} handed off by the assistant`} />
            <StatTile label="Resolved within SLA" value={<Num value={t.within_sla_rate} kind="percent" />} sub={`${t.resolved} resolved`} />
            <StatTile label="Median time to resolve" value={<Num value={data.resolve_seconds.median} kind="duration" />} sub={`p90 ${duration(data.resolve_seconds.p90)}`} />
            <StatTile label="Median first response" value={<Num value={data.first_response_seconds.median} kind="duration" />} sub={`p90 ${duration(data.first_response_seconds.p90)} · ${data.first_response_seconds.count} tickets`} />
            <StatTile label="In progress" value={<Num value={data.by_status.find((item) => item.key === "IN_PROGRESS")?.count || 0} />} sub="picked up by an agent" />
            <StatTile label="Waiting for pickup" value={<Num value={data.by_status.find((item) => item.key === "OPEN")?.count || 0} />} sub="status OPEN" />
          </Tiles>
          <Pair>
            <ChartCard title={`Opened vs resolved, ${PER[range]}`} about="While opened stays above resolved, the queue grows. Resolved uses the time of the resolving reply." table={timeTable(data.flow.buckets, flowLines, range)}>
              <TimeChart buckets={data.flow.buckets} series={flowLines} range={range} label="Tickets opened and resolved" />
            </ChartCard>
            <ChartCard title="Load by person" about="Open tickets each agent holds, beside what they resolved in this window. Unassigned is the pickup queue." table={<DataTable columns={["Agent", "Open", "Resolved"]} rows={data.load.map((row) => [row.key, row.open, row.resolved])} />}>
              <BarList rows={data.load.map((row) => ({ key: row.key, label: row.key, values: [row.open, row.resolved] }))} segments={[{ key: "open", label: "open", color: S1 }, { key: "resolved", label: "resolved", color: S2 }]} empty="No open or resolved tickets." />
            </ChartCard>
            <ChartCard title="Open tickets by priority" about="Priority sets the SLA clock, so a tall high column is the most urgent shape." table={countTable(data.by_priority, "open tickets")}>
              <Columns rows={data.by_priority.map((item) => ({ key: item.key, label: item.key, value: item.count }))} unit="open" />
            </ChartCard>
            <ChartCard title="Age of open tickets" about="How long open tickets have waited. Anything right of 1–3 d has likely missed its SLA." table={countTable(data.ageing, "open tickets")}>
              <Columns rows={data.ageing.map((item) => ({ key: item.key, label: item.key, value: item.count }))} unit="open" />
            </ChartCard>
          </Pair>
          <Panel title="Due next" about="Open tickets by SLA deadline, late ones first. Open the service desk to pick one up or reply.">
            <ActionList
              empty="The queue is empty."
              items={data.attention.map((ticket) => ({
                key: ticket.ticket_id,
                tone: ticket.overdue ? "bad" : new Date(ticket.due_at).getTime() - new Date(data.generated_at).getTime() < 4 * 3600000 ? "warn" : "",
                title: ticket.title,
                detail: `${ticket.priority} priority · ${ticket.status === "IN_PROGRESS" ? "in progress" : "open"} · ${ticket.assignee_id || "unassigned"} · ${ticket.reference}`,
                when: ticket.overdue ? until(ticket.due_at) : `due ${until(ticket.due_at)}`,
                href: "#desk",
              }))}
            />
          </Panel>
        </>
      )}
    </Frame>
  );
}

function ApprovalsTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Approvals>("approvals", range);
  const nameOf = usePeopleNames();
  const t = data?.tiles;
  const split = new Map((data?.split || []).map((item) => [item.key, item.count]));
  const parts: Part[] = [
    { key: "approved", label: "approved", value: split.get("approved") || 0, color: S1 },
    { key: "denied", label: "denied", value: split.get("denied") || 0, color: S2 },
    { key: "expired", label: "expired unanswered", value: split.get("expired") || 0, color: S3 },
    { key: "pending", label: "still pending", value: split.get("pending") || 0, color: MUTED, ink: "var(--foreground)" },
  ];
  const requestLines = data ? lines(data.requested, [["requested", "requests", S1]]) : [];
  const decisionLines = data ? lines(data.decisions, [["approved", "approved", S1], ["denied", "denied", S2], ["expired", "expired", S3]]) : [];
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Pending now" value={<Num value={t.pending} />} tone={t.pending ? "warn" : "good"} sub={`${t.escalated} escalated to a security lead`} />
            <StatTile label="Requested" value={<Num value={t.requested} />} sub={`${percent(t.escalation_rate)} escalated`} />
            <StatTile label="Approval rate" value={<Num value={t.approval_rate} kind="percent" />} sub={`${t.decided} decided · ${t.expired} expired`} />
            <StatTile label="Median time to decision" value={<Num value={data.decision_seconds.median} kind="duration" />} sub={`p90 ${duration(data.decision_seconds.p90)} · ${data.decision_seconds.count} decisions`} />
          </Tiles>
          <ChartCard title="Where requests ended" about={`Every access request opened in the last ${SPAN[range]}, by where it stands now. A wide expired block means approvers are not seeing requests in time.`} table={partsTable(parts, "requests")}>
            <SegmentedBar parts={parts} unit="requests" />
          </ChartCard>
          <Pair>
            <ChartCard title={`Requests, ${PER[range]}`} about="Access requests the assistant opened. Each waits on a durable approval signal that survives worker restarts." table={timeTable(data.requested.buckets, requestLines, range)}>
              <TimeChart buckets={data.requested.buckets} series={requestLines} range={range} label="Access requests" />
            </ChartCard>
            <ChartCard title={`Decisions, ${PER[range]}`} about="Approvals, denials and requests that expired with no answer, by when they were settled." table={timeTable(data.decisions.buckets, decisionLines, range, true)}>
              <TimeChart buckets={data.decisions.buckets} series={decisionLines} range={range} stacked label="Approval decisions" />
            </ChartCard>
            <ChartCard title="Decisions by approver" about="Who is carrying the approval load, and how often they say no." table={<DataTable columns={["Approver", "Approved", "Denied"]} rows={data.approvers.map((row) => [nameOf(row.key), row.approved, row.denied])} />}>
              <BarList rows={data.approvers.map((row) => ({ key: row.key, label: nameOf(row.key), values: [row.approved, row.denied] }))} segments={[{ key: "approved", label: "approved", color: S1 }, { key: "denied", label: "denied", color: S2 }]} empty="No one decided anything in this window." />
            </ChartCard>
            <ChartCard title="Requests by system" about="Which systems people ask to reach. A system near the top may deserve a standing role." table={countTable(data.systems, "requests")}>
              <BarList rows={counts(data.systems)} segments={[{ key: "requests", label: "requests", color: S1 }]} />
            </ChartCard>
          </Pair>
          <Panel title="Waiting longest" about="Pending requests, oldest first. Escalated ones need a security lead.">
            <ActionList
              empty="No request is waiting."
              items={data.pending.map((row) => ({
                key: row.approval_id,
                tone: row.escalated ? "bad" : "warn",
                title: askLine(nameOf(row.requester_id), row.role, row.system),
                detail: row.escalated ? "Escalated · waiting for a security lead" : "Waiting for a manager",
                when: `waiting ${duration(row.waiting_seconds)}`,
                href: "#approvals",
              }))}
            />
          </Panel>
        </>
      )}
    </Frame>
  );
}

function AccessTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Access>("access", range);
  const t = data?.tiles;
  const flowLines = data ? lines(data.flow, [["issued", "issued", S1], ["revoked", "revoked", S2]]) : [];
  const grantItem = (late: boolean) => (row: Access["expiring"][number]) => ({
    key: row.grant_id,
    tone: (late ? "bad" : row.seconds_left < 3600 ? "warn" : "") as "bad" | "warn" | "",
    title: `${row.requester_id} · ${row.role} on ${row.system}`,
    detail: late ? "Lease ended but the grant is still live: check the revoke workflow" : `Granted ${ago(row.granted_at)}`,
    when: late ? until(row.expires_at) : `ends ${until(row.expires_at)}`,
    href: late ? "#operations" : "#approvals",
  });
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Live access grants" value={<Num value={t.active} />} sub={`${t.leased} time-boxed · ${t.permanent} standing`} />
            <StatTile label="Ending within 24 h" value={<Num value={t.expiring} />} tone={t.expiring ? "warn" : ""} sub="revoked automatically when the lease ends" />
            <StatTile label="Late revocations" value={<Num value={t.overdue} />} tone={t.overdue ? "bad" : "good"} sub="lease over, grant still live" />
            <StatTile label="Median lease" value={<Num value={data.lease_seconds.median} kind="duration" />} sub={`${t.issued} issued · ${t.revoked} revoked`} />
          </Tiles>
          <Pair>
            <ChartCard title={`Grants issued vs revoked, ${PER[range]}`} about="Issued follows approvals; revoked follows lease timers. The two should track each other." table={timeTable(data.flow.buckets, flowLines, range)}>
              <TimeChart buckets={data.flow.buckets} series={flowLines} range={range} label="Grants issued and revoked" />
            </ChartCard>
            <ChartCard title="Live access by system and role" about="Every grant not yet revoked. Standing write or admin access is the first place to look in an audit." table={countTable(data.by_access, "live grants")}>
              <div className="grid gap-4">
                <Meter value={t.active ? t.leased / t.active : null} label="Share of live grants that are time-boxed" />
                <BarList rows={counts(data.by_access)} segments={[{ key: "grants", label: "live grants", color: S1 }]} empty="No live grants." />
              </div>
            </ChartCard>
          </Pair>
          <Pair>
            <Panel title="Leases ending soon" about="Grants whose lease ends within 24 hours, soonest first.">
              <ActionList empty="No lease ends in the next 24 hours." items={data.expiring.map(grantItem(false))} />
            </Panel>
            <Panel title="Leases that should have ended" about="The lease ended more than two minutes ago and the grant is still live.">
              <ActionList empty="Every ended lease was revoked on time." items={data.overdue.map(grantItem(true))} />
            </Panel>
          </Pair>
          <ChartCard title="Who was granted access" about={`Grants issued in the last ${SPAN[range]}, by person.`} table={countTable(data.requesters, "grants")}>
            <BarList rows={counts(data.requesters)} segments={[{ key: "grants", label: "grants", color: S1 }]} />
          </ChartCard>
        </>
      )}
    </Frame>
  );
}

function IncidentsTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Incidents>("incidents", range);
  const t = data?.tiles;
  const flowLines = data ? lines(data.flow, [["opened", "opened", S1], ["resolved", "resolved", S2]]) : [];
  const reportLines = data ? lines(data.reports, [["reports", "outage reports", S1]]) : [];
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Open incidents" value={<Num value={t.open} />} tone={t.open ? "warn" : "good"} sub={`${t.opened} opened · ${t.resolved} resolved`} />
            <StatTile label="Reports per incident" value={<Num value={t.reports_per_incident} kind="factor" />} sub={`${t.reports} reports · ${t.deduplicated} folded into existing incidents`} />
            <StatTile label="Median time to resolve" value={<Num value={data.resolve_seconds.median} kind="duration" />} sub={`p90 ${duration(data.resolve_seconds.p90)} · ${data.resolve_seconds.count} resolved`} />
            <StatTile label="Median time to first update" value={<Num value={data.first_update_seconds.median} kind="duration" />} sub="from opening to the first status note" />
          </Tiles>
          <Pair>
            <ChartCard title={`Incidents opened vs resolved, ${PER[range]}`} about="Fan-in keeps this low: many reports about one system become one incident." table={timeTable(data.flow.buckets, flowLines, range)}>
              <TimeChart buckets={data.flow.buckets} series={flowLines} range={range} label="Incidents opened and resolved" />
            </ChartCard>
            <ChartCard title={`Outage reports, ${PER[range]}`} about="Every report people sent. Compare with incidents opened to see how much deduplication saved the desk." table={timeTable(data.reports.buckets, reportLines, range)}>
              <TimeChart buckets={data.reports.buckets} series={reportLines} range={range} stacked label="Outage reports" />
            </ChartCard>
            <ChartCard title="Reporters per incident" about="Incidents opened in this window by how many people reported them. Bars to the right are storms that fan-in absorbed." table={countTable(data.reporters, "incidents")}>
              <Columns rows={data.reporters.map((item) => ({ key: item.key, label: `${item.key} reporter${item.key === "1" ? "" : "s"}`, value: item.count }))} unit="incidents" />
            </ChartCard>
            <ChartCard title="Affected systems" about="Incidents open now or active in this window, by the system people named." table={<DataTable columns={["System", "Open", "Resolved"]} rows={data.systems.map((row) => [row.key, row.open, row.total - row.open])} />}>
              <BarList rows={data.systems.map((row) => ({ key: row.key, label: row.key, values: [row.open, row.total - row.open] }))} segments={[{ key: "open", label: "open", color: S1 }, { key: "resolved", label: "resolved", color: S2 }]} empty="No incidents in this window." />
            </ChartCard>
          </Pair>
          <Panel title="Open incidents" about="Most-reported first. Post a status update or resolve from the operations console.">
            <ActionList
              empty="No open incidents."
              items={data.open.map((row) => ({
                key: row.incident_id,
                tone: row.reporters >= 5 ? "bad" : "warn",
                title: row.title,
                detail: `${row.system || "other"} · ${row.reporters} report${row.reporters === 1 ? "" : "s"}`,
                when: `open ${duration(row.age_seconds)}`,
                href: "#operations",
              }))}
            />
          </Panel>
        </>
      )}
    </Frame>
  );
}

function KnowledgeTab({ range }: { range: Range }) {
  const { data, stale, error } = useInsight<Knowledge>("knowledge", range);
  const t = data?.tiles;
  const status = new Map((data?.status || []).map((item) => [item.key, item.count]));
  const known = ["READY", "PROCESSING", "UPLOADED", "FAILED"];
  const parts: Part[] = [
    { key: "READY", label: "ready", value: status.get("READY") || 0, color: S1 },
    { key: "PROCESSING", label: "processing", value: status.get("PROCESSING") || 0, color: S2 },
    { key: "UPLOADED", label: "uploaded, waiting", value: status.get("UPLOADED") || 0, color: S3 },
    { key: "FAILED", label: "failed", value: status.get("FAILED") || 0, color: S4, ink: DARK_INK },
    { key: "other", label: "other", value: (data?.status || []).filter((item) => !known.includes(item.key)).reduce((sum, item) => sum + item.count, 0), color: MUTED, ink: "var(--foreground)" },
  ].filter((part) => part.key !== "other" || part.value > 0);
  const uploadLines = data ? lines(data.uploads, [["uploaded", "versions uploaded", S1], ["ready", "versions ready", S2]]) : [];
  const repairs = data
    ? [
        ...data.stuck.map((row) => ({ key: `stuck-${row.document_id}`, tone: "warn" as const, title: readable(row.title), detail: `Stuck in ${row.status.toLowerCase()} · the reconciler should pick it up`, when: `since ${ago(row.since)}`, href: "#operations" })),
        ...data.missing.map((row) => ({ key: `missing-${row.document_id}`, tone: "warn" as const, title: readable(row.title), detail: `${row.embedded} of ${row.chunks} passages embedded`, href: "#operations" })),
      ]
    : [];
  const groupLabel = (key: string) => ROLE_NAMES[key] ? `${ROLE_NAMES[key]} (${key})` : key;
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Documents ready" value={<Num value={t.ready} />} sub={`of ${t.documents} · ${t.in_flight} in flight · ${t.failed} failed`} />
            <StatTile label="Passages embedded" value={<Num value={t.coverage} kind="percent" />} tone={t.missing ? "warn" : "good"} sub={`${compact(t.embedded)} of ${compact(t.chunks)} in pgvector`} />
            <StatTile label="Waiting for the reconciler" value={<Num value={t.stuck + t.missing} />} tone={t.stuck + t.missing ? "warn" : "good"} sub={`${t.stuck} stuck · ${t.missing} missing embeddings`} />
            <StatTile label="Median upload to ready" value={<Num value={data.ready_seconds.median} kind="duration" />} sub={`${t.uploads} versions uploaded · p90 ${duration(data.ready_seconds.p90)}`} />
          </Tiles>
          <ChartCard title="Documents by status" about="Where every live document's newest version stands. Failed and long-processing versions are what the reconciler retries." table={partsTable(parts, "documents")}>
            <div className="grid gap-4">
              <SegmentedBar parts={parts} unit="documents" />
              <Meter value={t.coverage} label="Passages of active versions with an embedding" />
            </div>
          </ChartCard>
          <Pair>
            <ChartCard title={`Uploads and ready versions, ${PER[range]}`} about="When ready trails uploaded, ingest workers are backed up and KEDA should be adding pods." table={timeTable(data.uploads.buckets, uploadLines, range)}>
              <TimeChart buckets={data.uploads.buckets} series={uploadLines} range={range} label="Versions uploaded and ready" />
            </ChartCard>
            <ChartCard title="Most retrieved documents" about="Documents whose passages came back in searches. These carry the assistant; keep them current." table={<DataTable columns={["Document", "Searches"]} rows={data.top.map((row) => [row.title ? readable(row.title) : "Deleted document", row.count])} />}>
              <BarList rows={data.top.map((row) => ({ key: row.document_id, label: row.title ? readable(row.title) : "Deleted document", values: [row.count] }))} segments={[{ key: "searches", label: "searches", color: S1 }]} empty="No searches in this window." />
            </ChartCard>
            <ChartCard title="Who can read what" about="Documents per group in their access list. Retrieval filters by these groups before any passage reaches the model." table={countTable(data.groups, "documents", groupLabel)}>
              <BarList rows={counts(data.groups, groupLabel)} segments={[{ key: "documents", label: "documents", color: S1 }]} />
            </ChartCard>
            <Panel title="Needs the reconciler" about="Versions stuck past the stale window, or ready versions missing embeddings. Run the reconciler from the operations console.">
              <ActionList empty="Every document is ready and fully embedded." items={repairs} />
            </Panel>
          </Pair>
          <Pair>
            <Panel title="Knowledge gaps" about="Questions the assistant refused because nothing the asker may read matched. Each is matched to the search that ran just before the refusal.">
              <ActionList
                empty="No refused questions in this window."
                items={data.unanswered.map((row) => ({
                  key: row.run_id,
                  tone: "warn" as const,
                  title: row.query || "Question not found in the search log",
                  detail: `${row.asked_by || "someone"} · request ${row.run_id.slice(-8)}`,
                  when: ago(row.at),
                  href: "#operations",
                }))}
              />
            </Panel>
            <Panel title="Cold documents" about={`Ready documents no search returned in the last ${SPAN[range]}. Retire them or check their wording.`}>
              <ActionList empty="Every ready document was retrieved at least once." items={data.cold.map((row) => ({ key: row.document_id, tone: "" as const, title: readable(row.title), detail: "Not retrieved in this window", href: "#documents" }))} />
            </Panel>
          </Pair>
          <Pair>
            <Panel title="Most reused cached answers" about="Answers served again from the semantic cache, by hits. Uploading a new version purges the cached answers that cite it.">
              <ActionList empty="No cached answer has been reused yet." items={data.cache_top.map((row, index) => ({ key: `${index}-${row.question}`, tone: "" as const, title: row.question, detail: `${row.hits} cache hit${row.hits === 1 ? "" : "s"}`, when: `cached ${ago(row.created_at)}` }))} />
            </Panel>
            <Panel title="Deletions" about="Deleting a document purges its vectors, files and cached answers.">
              <div className="grid gap-3 sm:grid-cols-2">
                <StatTile label="Deletions requested" value={<Num value={data.deletions.requested} />} sub={`in the last ${SPAN[range]}`} />
                <StatTile label="Fully purged" value={<Num value={data.deletions.finished} />} sub={data.deletions.median_seconds == null ? "none finished in this window" : `median ${duration(data.deletions.median_seconds)} to purge`} />
              </div>
            </Panel>
          </Pair>
        </>
      )}
    </Frame>
  );
}

function ActivityTab({ range }: { range: Range }) {
  const [offset] = useState(() => -new Date().getTimezoneOffset());
  const { data, stale, error } = useInsight<Activity>("activity", range, `&tz=${offset}`);
  const t = data?.tiles;
  const volumeLines = data ? lines(data.volume, [["events", "audit events", S1]]) : [];
  return (
    <Frame data={data} stale={stale} error={error}>
      {data && t && (
        <>
          <Tiles>
            <StatTile label="Audit events" value={<Num value={t.events} />} sub={`in the last ${SPAN[range]}`} />
            <StatTile label="People and services acting" value={<Num value={t.actors} />} sub="distinct actors in the audit log" />
            <StatTile label="Operator actions" value={<Num value={t.ops_events} />} sub="chaos drills, reconciles, egress checks" />
            <StatTile label="Busiest hour" value={<Num value={data.heatmap.max} />} sub="events in one hour of one weekday" />
          </Tiles>
          <ChartCard title="When things happen" about="Audit events by weekday and hour, in your time zone. Darker is busier; plan maintenance in the pale cells." table={heatTable(data.heatmap.days, data.heatmap.grid, "events")}>
            <Heatmap days={data.heatmap.days} grid={data.heatmap.grid} max={data.heatmap.max} unit="events" />
          </ChartCard>
          <Pair>
            <ChartCard title={`Audit events, ${PER[range]}`} about="Everything the system wrote to the audit log: searches, guardrails, tool runs, approvals and revocations." table={timeTable(data.volume.buckets, volumeLines, range)}>
              <TimeChart buckets={data.volume.buckets} series={volumeLines} range={range} stacked label="Audit events" />
            </ChartCard>
            <ChartCard title="What kind of event" about="Audit events grouped by the part of the system that wrote them." table={countTable(data.families, "events", (key) => FAMILIES[key] || key)}>
              <BarList rows={counts(data.families, (key) => FAMILIES[key] || key)} segments={[{ key: "events", label: "events", color: S1 }]} />
            </ChartCard>
            <ChartCard title="Most common actions" about="The individual audit actions behind the families." table={countTable(data.actions, "events")}>
              <BarList rows={counts(data.actions)} segments={[{ key: "events", label: "events", color: S1 }]} />
            </ChartCard>
            <ChartCard title="Most active" about="Who or what wrote the most audit events. 'agent' and 'system' are the platform acting on someone's behalf." table={countTable(data.actors, "events")}>
              <BarList rows={counts(data.actors)} segments={[{ key: "events", label: "events", color: S1 }]} />
            </ChartCard>
          </Pair>
          <Pair>
            <ChartCard title="Operator actions by kind" about="Chaos drills and maintenance an operator ran from the console." table={countTable(data.ops_kinds, "actions")}>
              <BarList rows={counts(data.ops_kinds)} segments={[{ key: "actions", label: "actions", color: S1 }]} empty="No operator actions in this window." />
            </ChartCard>
            <Panel title="Operator log" about="The latest operator actions, newest first.">
              <ActionList
                empty="No operator actions in this window."
                items={data.ops_events.map((row, index) => ({
                  key: `${row.at}-${index}`,
                  tone: row.kind.startsWith("chaos.") ? ("warn" as const) : ("" as const),
                  title: row.kind,
                  detail: [`by ${row.actor}`, ...Object.entries(row.detail || {}).slice(0, 3).map(([key, value]) => `${key}: ${typeof value === "object" ? JSON.stringify(value) : String(value)}`)].join(" · "),
                  when: ago(row.at),
                  href: "#operations",
                }))}
              />
            </Panel>
          </Pair>
        </>
      )}
    </Frame>
  );
}
