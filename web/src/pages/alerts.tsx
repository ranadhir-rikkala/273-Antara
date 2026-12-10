import {
  BellOffIcon, BellRingIcon, CheckCheckIcon, ExternalLinkIcon, MailIcon, PhoneIcon, PlusIcon, SendIcon, SirenIcon, TimerIcon, Trash2Icon, UserRoundCheckIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { ChannelMark } from "@/components/channel-previews";
import { Empty, ErrorText, Filter, List, Metric, MetricStrip, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, postJson } from "@/lib/api";
import { DATE_TIME, minutesAgo } from "@/lib/antara";
import { alertLabels, groupAlerts, type AlertGroup } from "@/lib/ops";
import { tidyText } from "@/lib/numerals";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

type Severity = "critical" | "error" | "warning" | "info";
type Show = "firing" | "resolved" | "all";

export type AlertRow = {
  alert_id: number;
  fingerprint: string;
  name: string;
  status: "firing" | "resolved";
  severity: Severity;
  starts_at: string;
  fired_at: string;
  last_seen_at: string;
  ends_at: string | null;
  rule_id: string;
  summary: string;
  description: string;
  system: string;
  source_url: string;
  labels: Record<string, string>;
  fire_count: number;
  acked_by: string | null;
  acked_at: string | null;
  assignee: string | null;
  silenced_until: string | null;
  silenced: boolean;
  incident_id: string | null;
  subject: string;
};

export type AlertSummary = {
  firing: number;
  critical: number;
  unacknowledged: number;
  silenced: number;
  resolved_24h: number;
  mtta_seconds: number | null;
  mttr_seconds: number | null;
  window_days: number;
};

type AlertEvent = { kind: string; actor: string; detail: string; at: string };
type Contact = { contact_id: number; channel: "email" | "sms"; target: string; label: string; min_severity: Severity; enabled: boolean };
type OnCallView = { contacts: Contact[]; channels: { email: boolean; sms: boolean }; can_edit: boolean; severities: Severity[] };

const SEVERITY_TONE: Record<Severity, Tone> = { critical: "bad", error: "bad", warning: "warn", info: "" };
const SEVERITY_BAR: Record<Severity, string> = { critical: "bg-destructive", error: "bg-destructive/60", warning: "bg-waiting", info: "bg-primary/40" };
const SEVERITY_NAME: Record<Severity, string> = { critical: "Critical", error: "Error", warning: "Warning", info: "Info" };
const RANK: Record<Severity, number> = { critical: 4, error: 3, warning: 2, info: 1 };
const REACH: Record<Severity, string> = {
  critical: "Critical only",
  error: "Errors and worse",
  warning: "Warnings and worse",
  info: "Everything",
};
const EVENT_NAME: Record<string, string> = {
  fired: "Fired",
  refired: "Fired again",
  resolved: "Resolved",
  paged: "Paged",
  suppressed: "Not paged",
  acknowledged: "Acknowledged",
  assigned: "Assignment",
  silenced: "Silence",
  incident: "Incident",
};
const SILENCES: [string, string][] = [["60", "1 hour"], ["240", "4 hours"], ["1440", "24 hours"]];

export function spokenSeconds(seconds: number | null) {
  if (seconds === null) return "–";
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

function signozLink(base: string | undefined, alert?: AlertRow) {
  const root = base || "/signoz";
  return alert?.rule_id ? `${root}/alerts/overview?ruleId=${encodeURIComponent(alert.rule_id)}` : `${root}/alerts`;
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <StatusBadge tone={SEVERITY_TONE[severity]}>{SEVERITY_NAME[severity]}</StatusBadge>;
}

export function AlertsPage() {
  const { has, config } = useSession();
  const [show, setShow] = useState<Show>("firing");
  const [tab, setTab] = useState("alerts");
  const [open, setOpen] = useState<number | null>(null);
  const allowed = has("operators", "security-leads");
  const { data, error } = usePolled(allowed ? () => api<{ alerts: AlertRow[]; summary: AlertSummary }>(`/alerts?show=${show}`) : null, [show]);
  if (!allowed) {
    return (
      <Page>
        <Empty title="Operators and security leads only" icon={SirenIcon}>Switch to erin or dave to see alerts.</Empty>
      </Page>
    );
  }
  const summary = data?.summary;
  const rows = data?.alerts || [];
  const groups = groupAlerts(rows.filter((alert) => alert.status === "firing"));
  const cleared = rows.filter((alert) => alert.status !== "firing");
  return (
    <Page className="max-w-6xl">
      <PageHeader eyebrow="Teams" title="Alerts">
        <Button asChild variant="outline" size="sm">
          <a href={signozLink(config?.signoz_url)} target="_blank" rel="noopener">
            Alert rules in SigNoz <ExternalLinkIcon />
          </a>
        </Button>
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        SigNoz watches the queues, backpressure, pods, the model gateway, stuck documents and approvals, and posts every alert here. Each alert is
        kept once by its fingerprint, pages whoever is on call for its severity, and stays on the list until SigNoz says it has cleared.
      </p>
      <ErrorText>{error}</ErrorText>
      <MetricStrip>
        <Metric icon={SirenIcon} label="Firing now" value={summary?.firing ?? "–"} hint={summary ? `${summary.critical} critical or error` : undefined} tone={summary?.critical ? "bad" : summary?.firing ? "warn" : ""} />
        <Metric icon={BellRingIcon} label="Unacknowledged" value={summary?.unacknowledged ?? "–"} hint={summary?.silenced ? `${summary.silenced} silenced` : "nobody has picked these up"} tone={summary?.unacknowledged ? "warn" : ""} />
        <Metric icon={TimerIcon} label="Mean time to acknowledge" value={spokenSeconds(summary?.mtta_seconds ?? null)} hint={`last ${summary?.window_days ?? 7} days`} />
        <Metric icon={CheckCheckIcon} label="Resolved · 24 h" value={summary?.resolved_24h ?? "–"} hint={`mean time to resolve ${spokenSeconds(summary?.mttr_seconds ?? null)}`} tone="good" />
      </MetricStrip>
      <Tabs value={tab} onValueChange={setTab}>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <TabsList className="h-10 rounded-full p-1">
            <TabsTrigger className="rounded-full px-3.5" value="alerts"><SirenIcon /> Alerts</TabsTrigger>
            <TabsTrigger className="rounded-full px-3.5" value="oncall"><PhoneIcon /> On-call</TabsTrigger>
          </TabsList>
          {tab === "alerts" && <Filter value={show} onChange={setShow} options={[["firing", "Firing"], ["resolved", "Resolved"], ["all", "All"]]} />}
        </div>
        <TabsContent value="alerts">
          {data && !data.alerts.length ? (
            <Empty title={show === "resolved" ? "Nothing resolved this week" : "All clear"} icon={CheckCheckIcon}>
              {show === "resolved" ? "Alerts that cleared in the last seven days appear here." : "No SigNoz alert is firing. New ones appear here within a minute."}
            </Empty>
          ) : (
            <List>
              {groups.map((group) =>
                group.alerts.length > 1 ? (
                  <AlertGroupItem key={group.name} group={group} onOpen={setOpen} />
                ) : (
                  <AlertItem key={group.alerts[0].alert_id} alert={group.alerts[0]} onOpen={() => setOpen(group.alerts[0].alert_id)} />
                ),
              )}
              {cleared.map((alert) => <AlertItem key={alert.alert_id} alert={alert} onOpen={() => setOpen(alert.alert_id)} />)}
            </List>
          )}
        </TabsContent>
        <TabsContent value="oncall"><OnCall /></TabsContent>
      </Tabs>
      <AlertSheet alertId={open} onClose={() => setOpen(null)} />
    </Page>
  );
}

function AlertState({ alert }: { alert: AlertRow }) {
  if (alert.status === "resolved") return <StatusBadge tone="good">Resolved</StatusBadge>;
  if (alert.silenced) return <StatusBadge tone="">Silenced</StatusBadge>;
  if (alert.acked_by) return <StatusBadge tone="">Acknowledged</StatusBadge>;
  return <StatusBadge tone="warn">Triggered</StatusBadge>;
}

function AlertGroupItem({ group, onOpen }: { group: AlertGroup<AlertRow>; onOpen: (id: number) => void }) {
  return (
    <li className="relative px-5 pt-4 pb-1">
      <span className={cn("absolute inset-y-3 left-0 w-1 rounded-r-full", SEVERITY_BAR[group.severity as Severity])} aria-hidden />
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={group.severity as Severity} />
        <h3 className="font-semibold">{group.name}</h3>
        <span className="text-muted-foreground text-xs tabular-nums">{group.alerts.length} firing</span>
      </div>
      <p className="text-faint mt-1 text-xs">{group.alerts[0].system || "monitoring"} · the same rule fired for each of these</p>
      <ul className="mt-2 -mx-5 divide-y border-t">
        {group.alerts.map((alert) => <AlertItem key={alert.alert_id} alert={alert} title={alert.subject || alert.name} nested onOpen={() => onOpen(alert.alert_id)} />)}
      </ul>
    </li>
  );
}

function AlertItem({ alert, onOpen, title, nested }: { alert: AlertRow; onOpen: () => void; title?: string; nested?: boolean }) {
  const { refresh } = useSession();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const firing = alert.status === "firing";
  const ack = async () => {
    setBusy(true);
    setProblem(null);
    try {
      await postJson(`/alerts/${alert.alert_id}/ack`);
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="relative flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-start sm:gap-4">
      {!nested && <span className={cn("absolute inset-y-3 left-0 w-1 rounded-r-full", firing ? SEVERITY_BAR[alert.severity] : "bg-signal/40")} aria-hidden />}
      <button type="button" onClick={onOpen} className="w-full min-w-0 flex-1 space-y-1.5 text-start">
        <div className="flex flex-wrap items-center gap-2">
          {!nested && <SeverityBadge severity={alert.severity} />}
          <AlertState alert={alert} />
          <h3 className={cn("font-semibold", nested && "font-mono text-sm font-medium")}>{title || alert.name}</h3>
          {alert.fire_count > 1 && <span className="text-faint text-xs tabular-nums">×{alert.fire_count}</span>}
        </div>
        <p className="text-muted-foreground line-clamp-2 text-sm">{tidyText(alert.summary)}</p>
        <p className="text-faint flex flex-wrap gap-x-3 gap-y-1 text-xs">
          <span>{alert.system || "monitoring"}</span>
          <span>{firing ? `firing since ${minutesAgo(alert.fired_at)}` : `resolved ${minutesAgo(alert.ends_at || alert.last_seen_at)}`}</span>
          {alert.acked_by && <span>acknowledged by {alert.acked_by}</span>}
          {alert.assignee && <span>assigned to {alert.assignee}</span>}
          {alert.incident_id && <span className="text-primary">on an incident</span>}
        </p>
      </button>
      <div className="flex shrink-0 flex-wrap items-center gap-2 sm:max-w-60 sm:justify-end">
        {firing && !alert.acked_by && (
          <Button size="sm" variant="outline" className="rounded-full" disabled={busy} onClick={ack}>Acknowledge</Button>
        )}
        <Button size="sm" variant="ghost" className="rounded-full" onClick={onOpen}>Details</Button>
        {problem && <p role="alert" className="text-destructive basis-full text-xs sm:text-end">{problem}</p>}
      </div>
    </li>
  );
}

function AlertSheet({ alertId, onClose }: { alertId: number | null; onClose: () => void }) {
  const { identity, config, refresh } = useSession();
  const { data, error } = usePolled(alertId ? () => api<{ alert: AlertRow; events: AlertEvent[] }>(`/alerts/${alertId}`) : null, [alertId]);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const alert = data?.alert;
  const act = async (name: string, path: string, body?: unknown, done?: (reply: any) => string) => {
    setBusy(name);
    setProblem(null);
    setNotice(null);
    try {
      const reply = await postJson(`/alerts/${alertId}/${path}`, body);
      if (done) setNotice(done(reply));
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(null);
    }
  };
  const firing = alert?.status === "firing";
  return (
    <Sheet open={alertId !== null} onOpenChange={(next) => !next && (onClose(), setProblem(null), setNotice(null))}>
      <SheetContent className="w-full overflow-x-hidden overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-lg">
        {!alert ? (
          <div className="p-6"><ErrorText>{error || "Loading…"}</ErrorText></div>
        ) : (
          <>
            <SheetHeader className="gap-2 border-b px-6 pt-6 pb-5">
              <div className="flex flex-wrap items-center gap-2">
                <SeverityBadge severity={alert.severity} />
                <AlertState alert={alert} />
              </div>
              <SheetTitle className="font-display text-xl leading-snug">{alert.name}</SheetTitle>
              <SheetDescription className="break-words">{tidyText(alert.summary)}</SheetDescription>
            </SheetHeader>
            <div className="grid min-w-0 gap-6 px-6 pb-8">
              {alert.description && <p className="text-muted-foreground text-sm leading-relaxed break-words">{tidyText(alert.description)}</p>}
              <dl className="grid grid-cols-[8.5rem_1fr] gap-x-4 gap-y-2 text-sm">
                <Fact name="System">{alert.system || "monitoring"}</Fact>
                <Fact name={firing ? "Firing since" : "Fired"}>{DATE_TIME.format(new Date(alert.fired_at))}</Fact>
                {alert.ends_at && <Fact name="Resolved">{DATE_TIME.format(new Date(alert.ends_at))}</Fact>}
                <Fact name="Times fired">{alert.fire_count}</Fact>
                <Fact name="Acknowledged">{alert.acked_by ? `${alert.acked_by} · ${minutesAgo(alert.acked_at!)}` : "not yet"}</Fact>
                <Fact name="Assigned to">{alert.assignee || "nobody"}</Fact>
                {alert.silenced && <Fact name="Silenced until">{DATE_TIME.format(new Date(alert.silenced_until!))}</Fact>}
                <Fact name="Incident">{alert.incident_id ? <a className="text-primary hover:underline" href="#operations">Open on Operations</a> : "none"}</Fact>
              </dl>
              {alertLabels(alert.labels).length > 0 && (
                <div className="flex min-w-0 flex-wrap gap-1.5">
                  {alertLabels(alert.labels).map(([name, value]) => (
                    <span key={name} className="bg-muted text-muted-foreground max-w-full rounded-md px-2 py-0.5 text-xs break-words">
                      {name}: <span className="text-foreground">{value}</span>
                    </span>
                  ))}
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                {firing && !alert.acked_by && (
                  <Button size="sm" disabled={busy !== null} onClick={() => act("ack", "ack")}><CheckCheckIcon /> Acknowledge</Button>
                )}
                {alert.assignee === identity?.user ? (
                  <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => act("assign", "assign", { assignee: "" })}>Unassign me</Button>
                ) : (
                  <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => act("assign", "assign", { assignee: identity?.user })}><UserRoundCheckIcon /> Assign to me</Button>
                )}
                {alert.silenced ? (
                  <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => act("silence", "silence", { minutes: 0 })}>Lift silence</Button>
                ) : (
                  <Select onValueChange={(minutes) => act("silence", "silence", { minutes: Number(minutes) })}>
                    <SelectTrigger size="sm" className="w-36" aria-label="Silence for"><BellOffIcon /><SelectValue placeholder="Silence" /></SelectTrigger>
                    <SelectContent>{SILENCES.map(([value, label]) => <SelectItem key={value} value={value}>for {label}</SelectItem>)}</SelectContent>
                  </Select>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy !== null}
                  onClick={() => act("incident", "incident", undefined, (reply) => (reply.created ? "Incident opened. It is on the Operations page." : "Linked to the open incident on the Operations page."))}
                >
                  <SirenIcon /> {alert.incident_id ? "Incident" : "Open incident"}
                </Button>
                <Button asChild size="sm" variant="ghost">
                  <a href={signozLink(config?.signoz_url, alert)} target="_blank" rel="noopener">SigNoz <ExternalLinkIcon /></a>
                </Button>
              </div>
              {notice && <p role="status" className="text-signal text-sm">{notice}</p>}
              <ErrorText>{problem}</ErrorText>
              <div className="grid gap-3">
                <h4 className="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Timeline</h4>
                <ol className="border-border grid gap-3 border-s ps-4">
                  {(data?.events || []).map((event, index) => (
                    <li key={index} className="relative text-sm">
                      <i className={cn("absolute top-1.5 -left-[21px] size-2 rounded-full", event.kind === "fired" || event.kind === "refired" ? "bg-destructive" : event.kind === "resolved" ? "bg-signal" : "bg-primary/50")} aria-hidden />
                      <span className="font-medium">{EVENT_NAME[event.kind] ?? event.kind}</span>
                      <span className="text-faint"> · {event.actor} · {DATE_TIME.format(new Date(event.at))}</span>
                      <p className="text-muted-foreground break-words">{tidyText(event.detail)}</p>
                    </li>
                  ))}
                </ol>
              </div>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{name}</dt>
      <dd>{children}</dd>
    </>
  );
}

function OnCall() {
  const { refresh } = useSession();
  const { data, error } = usePolled(() => api<OnCallView>("/alerts/oncall"));
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const run = async (work: () => Promise<unknown>, done?: string) => {
    setProblem(null);
    setNotice(null);
    try {
      await work();
      if (done) setNotice(done);
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    }
  };
  const change = (contact: Contact, body: Partial<Contact>) =>
    run(() => api(`/alerts/oncall/${contact.contact_id}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }));
  if (!data) return <ErrorText>{error}</ErrorText>;
  const enabled = data.contacts.filter((contact) => contact.enabled);
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
      <section className="bg-card rounded-2xl border">
        <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-5">
          <div className="space-y-1">
            <h3 className="font-semibold">Who gets paged</h3>
            <p className="text-muted-foreground text-xs">Each contact is paged for alerts at or above its severity. Resolves are emailed, never texted.</p>
          </div>
          {data.can_edit && (
            <Button size="sm" variant="outline" disabled={!enabled.length} onClick={() => run(async () => {
              const sent = await postJson<{ queued: number; previewed: number }>("/alerts/oncall/test");
              setNotice(sent.previewed ? `Test page queued for ${sent.queued}; ${sent.previewed} went to the preview because the channel is not connected.` : `Test page sent to ${sent.queued}.`);
            })}>
              <SendIcon /> Send test page
            </Button>
          )}
        </div>
        <ul className="divide-y px-5 pt-3">
          {!data.contacts.length && <li className="text-muted-foreground py-6 text-center text-sm">Nobody is on call yet. Alerts are still kept here, but nobody is paged.</li>}
          {data.contacts.map((contact) => (
            <li key={contact.contact_id} className={cn("flex flex-wrap items-center gap-3 py-3", !contact.enabled && "opacity-60")}>
              <ChannelMark channel={contact.channel} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{contact.label || contact.target}</p>
                <p className="text-faint truncate font-mono text-xs">{contact.target}</p>
              </div>
              {data.can_edit ? (
                <>
                  <Select value={contact.min_severity} onValueChange={(value) => change(contact, { min_severity: value as Severity })}>
                    <SelectTrigger size="sm" className="w-44" aria-label="Pages for"><SelectValue /></SelectTrigger>
                    <SelectContent>{data.severities.map((severity) => <SelectItem key={severity} value={severity}>{REACH[severity]}</SelectItem>)}</SelectContent>
                  </Select>
                  <label className="text-muted-foreground flex items-center gap-2 text-xs">
                    <Checkbox checked={contact.enabled} onCheckedChange={(checked) => change(contact, { enabled: checked === true })} aria-label="Paging on" />
                    On
                  </label>
                  <Button size="icon-sm" variant="ghost" aria-label={`Remove ${contact.target}`} onClick={() => run(() => api(`/alerts/oncall/${contact.contact_id}`, { method: "DELETE" }))}>
                    <Trash2Icon />
                  </Button>
                </>
              ) : (
                <StatusBadge tone={contact.enabled ? "good" : ""}>{contact.enabled ? REACH[contact.min_severity] : "Off"}</StatusBadge>
              )}
            </li>
          ))}
        </ul>
        {data.can_edit && <AddContact severities={data.severities} onAdd={(body) => run(() => postJson("/alerts/oncall", body), `${body.target} is on call.`)} />}
        <div className="px-5 pb-5">
          {notice && <p role="status" className="text-signal text-sm">{notice}</p>}
          <ErrorText>{problem}</ErrorText>
        </div>
      </section>
      <aside className="grid content-start gap-4">
        <section className="bg-card rounded-2xl border p-5">
          <h3 className="mb-3 font-semibold">Channels</h3>
          <ChannelLine icon={MailIcon} name="Email" connected={data.channels.email} />
          <ChannelLine icon={PhoneIcon} name="SMS" connected={data.channels.sms} />
          <p className="text-faint mt-3 text-xs">Connect SMTP or a Twilio-compatible SMS account on <a className="text-primary hover:underline" href="#integrations">Integrations</a>. Until then, pages are rendered into the preview gallery.</p>
        </section>
        <section className="bg-card rounded-2xl border p-5">
          <h3 className="mb-3 font-semibold">Escalation by severity</h3>
          <ul className="grid gap-2.5 text-sm">
            {data.severities.map((severity) => {
              const reached = enabled.filter((contact) => RANK[severity] >= RANK[contact.min_severity]);
              return (
                <li key={severity} className="flex items-start justify-between gap-3">
                  <SeverityBadge severity={severity} />
                  <span className="text-muted-foreground text-end text-xs">
                    {reached.length ? reached.map((contact) => `${contact.channel === "sms" ? "SMS" : "Email"} · ${contact.label || contact.target}`).join(", ") : "Nobody is paged"}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      </aside>
    </div>
  );
}

function ChannelLine({ icon: Icon, name, connected }: { icon: typeof MailIcon; name: string; connected: boolean }) {
  return (
    <div className="flex items-center justify-between gap-3 py-1 text-sm">
      <span className="flex items-center gap-2"><Icon className="text-faint size-4" /> {name}</span>
      <StatusBadge tone={connected ? "good" : ""}>{connected ? "Connected" : "Previewing"}</StatusBadge>
    </div>
  );
}

function AddContact({ severities, onAdd }: { severities: Severity[]; onAdd: (body: { channel: string; target: string; label: string; min_severity: Severity }) => Promise<void> }) {
  const [channel, setChannel] = useState<"email" | "sms">("sms");
  const [target, setTarget] = useState("");
  const [label, setLabel] = useState("");
  const [severity, setSeverity] = useState<Severity>("critical");
  return (
    <form
      className="bg-muted/40 mx-5 my-4 grid gap-2 rounded-xl border p-3 sm:grid-cols-[7rem_1fr_1fr]"
      onSubmit={async (event) => {
        event.preventDefault();
        await onAdd({ channel, target: target.trim(), label: label.trim(), min_severity: severity });
        setTarget("");
        setLabel("");
      }}
    >
      <Select value={channel} onValueChange={(value) => setChannel(value as "email" | "sms")}>
        <SelectTrigger aria-label="Channel"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value="sms">SMS</SelectItem>
          <SelectItem value="email">Email</SelectItem>
        </SelectContent>
      </Select>
      <Input
        value={target}
        onChange={(event) => setTarget(event.target.value)}
        placeholder={channel === "sms" ? "+14155550100" : "oncall@northwind.example"}
        aria-label={channel === "sms" ? "Phone number" : "Email address"}
        type={channel === "sms" ? "tel" : "email"}
        required
        maxLength={254}
      />
      <Input value={label} onChange={(event) => setLabel(event.target.value)} placeholder="Name, for example Erin's phone" aria-label="Name" maxLength={80} />
      <Select value={severity} onValueChange={(value) => setSeverity(value as Severity)}>
        <SelectTrigger className="sm:col-span-2" aria-label="Pages for"><SelectValue /></SelectTrigger>
        <SelectContent>{severities.map((item) => <SelectItem key={item} value={item}>Pages for: {REACH[item].toLowerCase()}</SelectItem>)}</SelectContent>
      </Select>
      <Button type="submit" size="sm" className="h-9"><PlusIcon /> Add to on-call</Button>
    </form>
  );
}

export function AlertsStrip() {
  const { has } = useSession();
  const { data } = usePolled(has("operators", "security-leads") ? () => api<AlertSummary & { top: AlertRow[] }>("/alerts/summary") : null);
  if (!data) return null;
  return (
    <a href="#alerts" className="bg-card hover:shadow-raised mb-5 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-2xl border px-5 py-3.5 transition-shadow">
      <span className="flex items-center gap-2 text-sm font-semibold">
        <SirenIcon className={cn("size-4", data.critical ? "text-destructive" : data.firing ? "text-waiting" : "text-signal")} />
        {data.firing ? `${data.firing} alert${data.firing === 1 ? "" : "s"} firing` : "No alerts firing"}
      </span>
      {data.firing > 0 && (
        <span className="text-muted-foreground text-xs">{data.critical} critical or error · {data.unacknowledged} unacknowledged</span>
      )}
      <span className="flex min-w-0 flex-1 flex-wrap gap-2">
        {data.top.map((alert) => (
          <span key={alert.alert_id} className="flex min-w-0 items-center gap-1.5 text-xs">
            <SeverityBadge severity={alert.severity} />
            <span className="truncate">{alert.name}</span>
          </span>
        ))}
      </span>
      <span className="text-primary text-xs font-medium">Open Alerts ›</span>
    </a>
  );
}
