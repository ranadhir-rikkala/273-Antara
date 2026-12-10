import { CheckIcon, CopyIcon, InboxIcon, LockIcon, RotateCcwIcon, SendIcon, ServerIcon, ShieldAlertIcon, TriangleAlertIcon, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { ChannelMark, PreviewFrames } from "@/components/channel-previews";
import { Empty, ErrorText, Filter, List, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, postJson } from "@/lib/api";
import { waitedFor } from "@/lib/antara";
import { audienceOf, CATEGORY_LABELS, CHANNEL_NAMES, type ChannelCard, type ChannelKey, type DeliveryRow, type DeliveryStatus, type IntegrationsView, type PreviewRow } from "@/lib/channels";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

type TestResult = { delivery_id: number; channel: ChannelKey; target: string; previewed: boolean; dispatchers: number };
type StatusFilter = "all" | DeliveryStatus;
type ChannelFilter = "all" | ChannelKey;

const STATUS_FILTERS: [StatusFilter, string][] = [["all", "All"], ["PENDING", "Waiting"], ["SENT", "Sent"], ["FAILED", "Dead letters"], ["SKIPPED", "Skipped"]];
const CHANNEL_FILTERS: [ChannelFilter, string][] = [["all", "Every channel"], ["slack", "Slack"], ["teams", "Teams"], ["email", "Email"], ["sms", "SMS"], ["webhook", "Webhook"], ["preview", "Preview"]];

function deliveryState(row: DeliveryRow): [Tone, string] {
  if (row.status === "SENT") return ["good", row.channel === "preview" ? "Previewed" : "Sent"];
  if (row.status === "FAILED") return ["bad", "Dead letter"];
  if (row.status === "SKIPPED") return ["", "Skipped"];
  if (row.in_flight) return ["warn", "Sending"];
  return ["warn", row.attempts > 0 ? `Retrying · attempt ${row.attempts + 1}` : "Queued"];
}

function cardState(card: ChannelCard, running: boolean): [Tone, string] {
  if (card.key === "preview") return ["good", "Always on"];
  if (!running) return ["", "Notifier not running"];
  return card.configured ? ["good", "Connected"] : ["", "Not connected · previewing"];
}

export function IntegrationsPage() {
  const { refresh } = useSession();
  const { data, error } = usePolled(() => api<IntegrationsView>("/integrations"));
  const [guide, setGuide] = useState<ChannelCard | "all" | null>(null);
  const [tab, setTab] = useState("log");
  const running = (data?.dispatchers.length ?? 0) > 0;
  const total = (status: DeliveryStatus) => (data?.channels || []).reduce((sum, card) => sum + (card.key === "preview" && status === "SENT" ? 0 : card.stats[status]), 0);
  const previewed = data?.channels.find((card) => card.key === "preview")?.stats.SENT ?? 0;

  return (
    <Page className="max-w-6xl">
      <PageHeader title="Integrations">
        {data && (
          <StatusBadge tone={running ? "good" : "warn"}>
            {running ? `${data.dispatchers.length} notifier${data.dispatchers.length === 1 ? "" : "s"} live` : "No notifier running"}
          </StatusBadge>
        )}
        <Button variant="outline" size="sm" onClick={() => setGuide("all")}>Connect channels</Button>
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        Every notice is written to the outbox in the same transaction as the change that caused it. The notifier pods fan it out to Slack, Teams,
        email and a signed webhook, retry with backoff and park what keeps failing as a dead letter. Anything meant for a channel that is not
        connected is rendered exactly as it would be sent and kept in the preview.
      </p>
      <ErrorText>{error}</ErrorText>

      {data && (
        <>
          <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
            <Kpi icon={SendIcon} label={`Sent · ${data.window_hours} h`} value={total("SENT")} />
            <Kpi icon={RotateCcwIcon} label="Waiting or retrying" value={total("PENDING")} />
            <Kpi icon={TriangleAlertIcon} label="Dead letters" value={total("FAILED")} tone={total("FAILED") > 0 ? "bad" : ""} />
            <Kpi icon={InboxIcon} label={`Previewed · ${data.window_hours} h`} value={previewed} />
          </div>

          <Dispatchers view={data} />

          <div className="mb-10 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {data.channels.map((card) => (
              <ChannelPanel key={card.key} card={card} running={running} onGuide={() => setGuide(card)} onSent={refresh} />
            ))}
          </div>

          <h2 className="mb-3 text-base font-semibold">Who hears what</h2>
          <Routing view={data} />

          <Tabs value={tab} onValueChange={setTab} className="mt-10">
            <TabsList className="mb-4 h-10 rounded-full p-1">
              <TabsTrigger className="rounded-full px-3.5" value="log">Delivery log</TabsTrigger>
              <TabsTrigger className="rounded-full px-3.5" value="preview">Preview gallery</TabsTrigger>
            </TabsList>
            <TabsContent value="log"><DeliveryLog /></TabsContent>
            <TabsContent value="preview"><Gallery /></TabsContent>
          </Tabs>

          <ConnectDialog
            open={guide !== null}
            onOpenChange={(open) => !open && setGuide(null)}
            card={guide === "all" ? null : guide}
            command={data.command}
          />
        </>
      )}
    </Page>
  );
}

function Kpi({ icon: Icon, label, value, tone = "" }: { icon: LucideIcon; label: string; value: number; tone?: Tone }) {
  return (
    <div className="bg-card/60 rounded-2xl border px-4 py-3.5">
      <div className="text-faint flex items-center gap-1.5 text-xs">
        <Icon className="size-3.5" />
        {label}
      </div>
      <div className={cn("mt-1 text-2xl font-semibold tabular-nums", tone === "bad" && "text-destructive")}>{value}</div>
    </div>
  );
}

function Dispatchers({ view }: { view: IntegrationsView }) {
  if (view.dispatchers.length === 0) {
    return (
      <p className="border-waiting/40 text-muted-foreground mb-6 rounded-2xl border border-dashed px-4 py-3 text-sm">
        No notifier has checked in for 30 seconds. Notices still wait safely in the outbox and go out once a notifier pod starts.
      </p>
    );
  }
  return (
    <div className="text-muted-foreground mb-6 flex flex-wrap items-center gap-2 text-xs">
      <ServerIcon className="size-3.5" />
      {view.dispatchers.map((replica) => (
        <span key={replica.replica_id} className="bg-card/60 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1">
          <i className="bg-signal size-1.5 rounded-full" aria-hidden />
          <span className="font-mono">{replica.replica_id}</span>
          <span className="text-faint">on {replica.host || "unknown node"} · seen {waitedFor(replica.last_seen)} ago</span>
        </span>
      ))}
      <span className="text-faint">Each delivery is leased to one notifier, so two replicas never send it twice.</span>
    </div>
  );
}

function ChannelPanel({ card, running, onGuide, onSent }: { card: ChannelCard; running: boolean; onGuide: () => void; onSent: () => void }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [tone, label] = cardState(card, running);
  const test = async () => {
    setBusy(true);
    setProblem(null);
    try {
      setResult(await postJson<TestResult>(`/integrations/${card.key}/test`, {}));
      onSent();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const { stats } = card;
  return (
    <section className="bg-card/60 flex flex-col gap-3 rounded-2xl border p-4">
      <header className="flex items-center gap-3">
        <ChannelMark channel={card.key} className="size-9 rounded-xl" />
        <div className="min-w-0 flex-1">
          <h3 className="truncate font-medium">{card.name}</h3>
          <StatusBadge tone={tone} className="mt-0.5 h-5 px-2">{label}</StatusBadge>
        </div>
      </header>
      {card.reach.length > 0 ? (
        <div className="flex flex-wrap gap-1.5">
          {card.reach.map((item) => <span key={item} className="bg-muted text-muted-foreground rounded-full px-2 py-0.5 text-xs">{item}</span>)}
        </div>
      ) : (
        <p className="text-faint text-xs">Reaches nobody yet. Its messages land in the preview.</p>
      )}
      {card.hints.length > 0 && (
        <ul className="text-muted-foreground grid gap-0.5 font-mono text-[11px]">
          {card.hints.map((hint) => <li key={hint} className="truncate">{hint}</li>)}
        </ul>
      )}
      <p className="text-faint text-xs tabular-nums">
        {stats.SENT} sent · {stats.PENDING} waiting · {stats.FAILED} dead · {stats.SKIPPED} skipped
        {stats.last_sent_at && <> · last {waitedFor(stats.last_sent_at)} ago</>}
      </p>
      {stats.last_error && <p className="text-destructive line-clamp-2 text-xs">{stats.last_error}</p>}
      {result && (
        <p className="text-muted-foreground flex items-start gap-1.5 text-xs" role="status">
          <CheckIcon className="text-signal mt-0.5 size-3.5 shrink-0" />
          <span>
            Test #{result.delivery_id} queued for {result.previewed ? "the preview" : CHANNEL_NAMES[result.channel]}
            {result.target && result.target !== "webhook" ? ` → ${audienceOf(result.target)}` : ""}
            {result.dispatchers === 0 ? ". It goes out when a notifier starts." : "."}
          </span>
        </p>
      )}
      <ErrorText>{problem}</ErrorText>
      <footer className="mt-auto flex gap-2 pt-1">
        {card.key !== "preview" && <Button variant="outline" size="sm" onClick={onGuide}>How to connect</Button>}
        <Button variant="secondary" size="sm" onClick={test} disabled={busy}>
          <SendIcon /> {busy ? "Sending…" : "Send test"}
        </Button>
      </footer>
    </section>
  );
}

function Mark({ on, children }: { on: boolean; children?: string }) {
  return on ? (
    <span className="inline-flex items-center gap-1 text-xs"><CheckIcon className="text-signal size-3.5" />{children}</span>
  ) : (
    <span className="text-faint text-xs">—</span>
  );
}

function Routing({ view }: { view: IntegrationsView }) {
  return (
    <div className="bg-card/60 overflow-x-auto rounded-2xl border">
      <table className="w-full text-sm">
        <thead className="text-faint text-left text-xs">
          <tr className="border-b">
            <th className="px-4 py-2.5 font-normal">Notice</th>
            <th className="px-3 py-2.5 font-normal">Slack or Teams DM</th>
            <th className="px-3 py-2.5 font-normal">Email</th>
            <th className="px-3 py-2.5 font-normal">Room</th>
            <th className="px-3 py-2.5 font-normal">Webhook</th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {view.routing.map((row) => (
            <tr key={row.key}>
              <td className="px-4 py-3">
                <span className="flex items-center gap-1.5 font-medium">
                  {row.label}
                  {row.mandatory && <span className="text-waiting inline-flex items-center gap-0.5 text-[11px] font-normal"><LockIcon className="size-3" />Required</span>}
                </span>
                <span className="text-muted-foreground text-xs">{row.description}</span>
              </td>
              <td className="px-3 py-3"><Mark on={row.chat}>{row.mandatory ? "Always" : "On"}</Mark></td>
              <td className="px-3 py-3"><Mark on={row.email}>{row.mandatory ? "Always" : "On"}</Mark></td>
              <td className="px-3 py-3">{row.room ? <span className="inline-flex items-center gap-1 text-xs">{row.room === "security" && <ShieldAlertIcon className="size-3.5" />}#{row.room === "ops" ? "it-ops" : row.room} <span className="text-faint">· {view.rooms[row.room]}</span></span> : <Mark on={false} />}</td>
              <td className="px-3 py-3"><Mark on={row.webhook}>Signed</Mark></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-faint border-t px-4 py-2.5 text-xs">
        People change the switched-on defaults under Notification settings. Approvals and access changes go only to the people they name; rooms hear incidents and, through a security-leads channel, escalations.
      </p>
    </div>
  );
}

function DeliveryLog() {
  const { refresh } = useSession();
  const [status, setStatus] = useState<StatusFilter>("all");
  const [channel, setChannel] = useState<ChannelFilter>("all");
  const [problem, setProblem] = useState<string | null>(null);
  const query = new URLSearchParams({ limit: "100", ...(status === "all" ? {} : { status }), ...(channel === "all" ? {} : { channel }) });
  const { data, error } = usePolled(() => api<DeliveryRow[]>(`/integrations/deliveries?${query}`), [status, channel]);
  const again = async (row: DeliveryRow) => {
    setProblem(null);
    try {
      await postJson(`/integrations/deliveries/${row.delivery_id}/retry`, {});
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    }
  };
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Filter value={status} onChange={setStatus} options={STATUS_FILTERS} />
        <Filter value={channel} onChange={setChannel} options={CHANNEL_FILTERS} />
      </div>
      <ErrorText>{error || problem}</ErrorText>
      {data && data.length === 0 && <Empty title="No deliveries here">Send a test from a channel card, or ask for access in the assistant to see notices fan out.</Empty>}
      {data && data.length > 0 && (
        <List>
          {data.map((row) => {
            const [tone, label] = deliveryState(row);
            return (
              <li key={row.delivery_id} className="flex items-start gap-3 px-4 py-3">
                <ChannelMark channel={row.channel} className="mt-0.5" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{row.title}</p>
                  <p className="text-muted-foreground truncate text-xs">
                    {CATEGORY_LABELS[row.category] ?? row.category} · {CHANNEL_NAMES[row.channel]} → {audienceOf(row.target) || "the tester"} · #{row.delivery_id}
                  </p>
                  {row.last_error && <p className={cn("mt-0.5 line-clamp-2 text-xs", row.status === "FAILED" ? "text-destructive" : "text-waiting")}>{row.last_error}</p>}
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <StatusBadge tone={tone}>{label}</StatusBadge>
                  <span className="text-faint text-[11px] tabular-nums">
                    {row.attempts} attempt{row.attempts === 1 ? "" : "s"} · {waitedFor(row.sent_at || row.created_at)} ago
                  </span>
                  {(row.status === "FAILED" || row.status === "SKIPPED") && (
                    <Button variant="ghost" size="xs" onClick={() => again(row)}><RotateCcwIcon /> Send again</Button>
                  )}
                </div>
              </li>
            );
          })}
        </List>
      )}
    </div>
  );
}

function Gallery() {
  const { data, error } = usePolled(() => api<PreviewRow[]>("/integrations/preview?limit=24"));
  return (
    <div className="grid gap-3">
      <ErrorText>{error}</ErrorText>
      {data && data.length === 0 && <Empty title="Nothing previewed yet">Messages for channels that are not connected appear here, rendered as Slack, Teams, email or webhook.</Empty>}
      {data && data.length > 0 && (
        <div className="grid gap-5 lg:grid-cols-2">
          {data.map((row) => (
            <article key={row.delivery_id} className="grid content-start gap-2">
              <p className="text-muted-foreground flex items-center gap-2 text-xs">
                <span className="text-foreground font-medium">{CATEGORY_LABELS[row.category] ?? row.category}</span>
                <span className="truncate">to {row.payload.audience || audienceOf(row.target)}</span>
                <span className="text-faint ms-auto shrink-0">{waitedFor(row.created_at)} ago</span>
              </p>
              <PreviewFrames payload={row.payload} />
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="relative">
      <pre className="bg-muted/60 max-h-64 overflow-auto rounded-xl border p-3 pe-12 font-mono text-[11px] leading-relaxed">{command}</pre>
      <Button variant="ghost" size="icon-sm" className="absolute top-2 right-2" onClick={copy} aria-label="Copy command">
        {copied ? <CheckIcon /> : <CopyIcon />}
      </Button>
    </div>
  );
}

function ConnectDialog({ open, onOpenChange, card, command }: { open: boolean; onOpenChange: (open: boolean) => void; card: ChannelCard | null; command: string }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2.5">
            {card && <ChannelMark channel={card.key} />}
            {card ? `Connect ${card.name}` : "Connect every channel at once"}
          </DialogTitle>
          <DialogDescription>
            Credentials live only in the antara-channels Kubernetes secret, read by the notifier pods. Antara never stores them or shows them back; the
            cards show a masked hint once a notifier has loaded them.
          </DialogDescription>
        </DialogHeader>
        {card ? (
          <ol className="grid gap-0">
            {card.steps.map((step, index) => (
              <li key={step.title} className="relative flex gap-3 pb-5 last:pb-0">
                {index < card.steps.length - 1 && <span className="bg-border absolute top-7 bottom-0 left-3 w-px" aria-hidden />}
                <span className="bg-foreground text-background z-10 flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold">{index + 1}</span>
                <div className="grid min-w-0 gap-1 pt-0.5">
                  <p className="text-sm font-medium">{step.title}</p>
                  <p className="text-muted-foreground text-sm leading-relaxed">{step.detail}</p>
                  {index === card.steps.length - 1 && card.command && <CopyCommand command={card.command} />}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <div className="grid gap-3">
            <p className="text-muted-foreground text-sm">Leave out the lines for channels you do not use. Every channel you leave out keeps landing in the preview.</p>
            <CopyCommand command={command} />
          </div>
        )}
        {card && card.env.length > 0 && (
          <p className="text-faint text-xs">
            Keys: <span className="font-mono">{card.env.join(", ")}</span>
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
