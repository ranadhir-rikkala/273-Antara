import {
  ArrowLeftIcon, BotIcon, CalendarClockIcon, CheckCheckIcon, ClipboardCheckIcon, DownloadIcon, GitCompareArrowsIcon, PlayIcon, PlusIcon,
  ScrollTextIcon, ShieldAlertIcon, ShieldCheckIcon, SparklesIcon,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Empty, ErrorText, Filter, List, Metric, MetricStrip, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, apiBlob, postJson } from "@/lib/api";
import { DATE_TIME, minutesAgo } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export const GovernanceIcon = ShieldCheckIcon;

type Severity = "high" | "medium" | "low";
type Recommendation = {
  recommendation_id: string;
  kind: string;
  category: "access" | "drift";
  severity: Severity;
  action: string;
  action_label: string;
  status: string;
  title: string;
  summary: string;
  explanation: string;
  explained_by: string | null;
  evidence: Record<string, unknown>;
  grant_id: string | null;
  holder_id: string | null;
  holder_name: string | null;
  system: string | null;
  role: string | null;
  created_at: string | null;
  decided_at: string | null;
  decided_by: string | null;
  decided_by_name: string | null;
  decision_note: string | null;
  outcome: Record<string, unknown> | null;
  can_act: boolean;
};
type Tally = { open: number; actionable: number; by_severity: Record<Severity, number> };
type Overview = {
  open: number;
  access: Tally;
  drift: Tally;
  last_scan: { scan_id: string; trigger: string; started_at: string; finished_at: string | null; stats: Record<string, number> } | null;
  permissions: { act: boolean; scan: boolean; start_review: boolean; export: boolean };
};
type Progress = { total: number; decided: number; pending: number; keep: number; revoke: number; read: number };
type Review = {
  review_id: string;
  name: string;
  department: string | null;
  created_by: string;
  created_at: string;
  deadline: string;
  auto_revoke: boolean;
  status: "OPEN" | "CLOSED";
  closed_at: string | null;
  progress: Progress;
  waiting_on_me?: number;
};
type ReviewItem = {
  item_id: string;
  grant_id: string;
  holder_id: string;
  holder_name: string;
  department: string;
  reviewer_name: string;
  system: string;
  role: string;
  granted_at: string | null;
  expires_at: string | null;
  decision: "keep" | "revoke" | "read" | null;
  decided_by: string | null;
  note: string | null;
  outcome: string | null;
  can_decide: boolean;
};
type AuditRow = { audit_id: number; actor_id: string; action: string; detail: Record<string, unknown>; created_at: string };

const SEVERITY_TONE: Record<Severity, Tone> = { high: "bad", medium: "warn", low: "" };
const SEVERITY_BAR: Record<Severity, string> = { high: "bg-destructive", medium: "bg-waiting", low: "bg-primary/40" };
const KIND_LABEL: Record<string, string> = {
  unused: "Unused access",
  "excessive-privilege": "Excessive privilege",
  "no-longer-eligible": "Held past need",
  "sod-conflict": "Separation of duties",
  "orphaned-holder": "Orphaned access",
  "orphaned-owner": "Owner left",
  "expiring-soon": "Expiring soon",
  "expired-lease": "Expired lease",
  "drift-missing": "Missing on the live system",
  "drift-orphan": "Leftover binding",
  "drift-unknown": "Unknown binding",
};
const STATUS: Record<string, [string, Tone]> = {
  OPEN: ["Open", "warn"],
  ACCEPTED: ["Accepted", "good"],
  DISMISSED: ["Dismissed", ""],
  AUTO_APPLIED: ["Fixed by the agent", "good"],
  RESOLVED: ["Cleared", "good"],
  FAILED: ["Failed", "bad"],
};
const DECISION: Record<string, [string, Tone]> = { keep: ["Kept", "good"], revoke: ["Revoked", "bad"], read: ["Changed to read", "warn"] };
const DEPARTMENTS = ["Engineering", "Finance", "Sales", "People", "IT", "Security", "Executive"];
const FACT_NAMES: Record<string, string> = {
  holder: "Holder",
  resource: "Resource",
  role: "Access",
  granted_at: "Granted",
  expires_at: "Ends",
  last_used_at: "Last used",
  unused_days: "Unused window (days)",
  department: "Department",
  audience: "Who may hold it",
  rule: "Policy rule",
  rationale: "Why it matters",
  left: "Holds",
  right: "And also",
  holder_state: "Holder",
  owner: "Owner",
  owner_state: "Owner status",
  overdue_minutes: "Overdue (minutes)",
  principal: "Identity",
  binding: "Binding",
  connector: "Connector",
  locator: "Where",
};
const MIN_REASON = 5;

function when(iso: string | null | undefined) {
  return iso ? DATE_TIME.format(new Date(iso)) : "–";
}

function shownFact(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value)) return when(value);
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

function useOverview(allowed: boolean) {
  return usePolled(allowed ? () => api<Overview>("/governance/overview") : null);
}

export function GovernancePage() {
  const { has, refresh } = useSession();
  const allowed = has("managers", "security-leads", "auditors");
  const { data: overview, error } = useOverview(allowed);
  const { data: reviews } = usePolled(allowed ? () => api<Review[]>("/governance/reviews") : null);
  const [tab, setTab] = useState("recommendations");
  const [scanning, setScanning] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  if (!allowed) {
    return (
      <Page>
        <Empty title="Security leads, managers and auditors only" icon={ShieldCheckIcon}>Switch to dave, carol or an auditor to see access governance.</Empty>
      </Page>
    );
  }
  const permissions = overview?.permissions;
  const access = overview?.access;
  const drift = overview?.drift;
  const openReviews = (reviews || []).filter((review) => review.status === "OPEN");
  const waiting = openReviews.reduce((sum, review) => sum + (review.waiting_on_me || 0), 0);
  const scan = async () => {
    setScanning(true);
    setNotice(null);
    try {
      const reply = await postJson<{ status: string }>("/governance/scan");
      setNotice(reply.status === "running" ? "A scan is already running." : "Scan started. New findings appear here within a minute.");
      setTimeout(refresh, 4000);
    } catch (failure) {
      setNotice((failure as Error).message);
    } finally {
      setScanning(false);
    }
  };
  const last = overview?.last_scan;
  return (
    <Page className="max-w-6xl">
      <PageHeader eyebrow="Teams" title="Access governance">
        {permissions?.scan && (
          <Button size="sm" className="rounded-full" disabled={scanning} onClick={scan}>
            <PlayIcon /> Run the agent now
          </Button>
        )}
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        The governance agent checks every live grant against fixed rules: unused access, write where read is enough, access held past need,
        separation-of-duties conflicts, orphaned access and leases about to end. It also compares Antara's records with the live cloud and
        Kubernetes bindings. Rules decide; the local model only rewords the finding. Only expired-lease cleanup and drift repair run on their own.
      </p>
      {notice && <p role="status" className="text-primary -mt-3 mb-5 text-sm">{notice}</p>}
      <ErrorText>{error}</ErrorText>
      <MetricStrip>
        <Metric icon={ShieldAlertIcon} label="Open recommendations" value={access?.open ?? "–"} hint={access ? `${access.actionable} you can act on` : undefined} tone={access?.by_severity.high ? "bad" : access?.open ? "warn" : ""} />
        <Metric icon={SparklesIcon} label="High severity recommendations" value={access?.by_severity.high ?? "–"} hint={access ? `${access.by_severity.medium} medium · ${access.by_severity.low} low` : undefined} tone={access?.by_severity.high ? "bad" : ""} />
        <Metric icon={GitCompareArrowsIcon} label="Drift findings" value={drift?.open ?? "–"} hint={drift?.open ? `${drift.actionable} you can act on · ${drift.by_severity.high} high` : "every binding matches a grant"} tone={drift?.by_severity.high ? "bad" : drift?.open ? "warn" : ""} />
        <Metric icon={ClipboardCheckIcon} label="Reviews open" value={reviews ? openReviews.length : "–"} hint={waiting ? `${waiting} grants wait on you` : "nothing waits on you"} tone={waiting ? "warn" : ""} />
      </MetricStrip>
      <Tabs value={tab} onValueChange={setTab}>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <TabsList className="h-10 rounded-full p-1">
            <TabsTrigger className="rounded-full px-3.5" value="recommendations"><BotIcon /> Recommendations<TabCount count={access?.open} /></TabsTrigger>
            <TabsTrigger className="rounded-full px-3.5" value="reviews"><ClipboardCheckIcon /> Access reviews<TabCount count={reviews ? openReviews.length : undefined} /></TabsTrigger>
            <TabsTrigger className="rounded-full px-3.5" value="drift"><GitCompareArrowsIcon /> Drift<TabCount count={drift?.open} /></TabsTrigger>
            {permissions?.export && <TabsTrigger className="rounded-full px-3.5" value="audit"><ScrollTextIcon /> Audit trail</TabsTrigger>}
          </TabsList>
          {last && (
            <span className="text-faint text-xs">
              Last scan {minutesAgo(last.started_at)} · {last.trigger === "manual" ? "run by hand" : "on schedule"}
              {last.stats?.cleaned ? ` · ${last.stats.cleaned} expired cleaned` : ""}
              {last.stats?.drift_repaired ? ` · ${last.stats.drift_repaired} drift repaired` : ""}
            </span>
          )}
        </div>
        <TabsContent value="recommendations"><Findings category="access" /></TabsContent>
        <TabsContent value="reviews"><Reviews reviews={reviews} canStart={Boolean(permissions?.start_review)} /></TabsContent>
        <TabsContent value="drift"><Findings category="drift" /></TabsContent>
        {permissions?.export && <TabsContent value="audit"><AuditTrail /></TabsContent>}
      </Tabs>
    </Page>
  );
}

function TabCount({ count }: { count: number | undefined }) {
  if (!count) return null;
  return <span className="bg-primary/10 text-primary ms-0.5 rounded-full px-1.5 text-[11px] font-medium tabular-nums">{count}</span>;
}

function Findings({ category }: { category: "access" | "drift" }) {
  const [show, setShow] = useState<"open" | "decided">("open");
  const { data, error } = usePolled(() => api<Recommendation[]>(`/governance/recommendations?status=${show}&category=${category}`), [show, category]);
  const [open, setOpen] = useState<Recommendation | null>(null);
  const [acting, setActing] = useState<{ item: Recommendation; mode: "accept" | "dismiss" } | null>(null);
  const empty = category === "access"
    ? show === "open" ? ["No open recommendations", "The agent found nothing that needs a person. It checks again on its schedule."] : ["Nothing decided yet", "Accepted, dismissed and automatic fixes are kept here."]
    : show === "open" ? ["No drift", "Every live binding matches a grant Antara recorded."] : ["No drift history", "Bindings the agent put back or removed are listed here."];
  return (
    <div className="grid gap-4">
      <div className="flex justify-end">
        <Filter value={show} onChange={setShow} options={[["open", "Open"], ["decided", "History"]]} />
      </div>
      <ErrorText>{error}</ErrorText>
      {data && !data.length ? (
        <Empty title={empty[0]} icon={CheckCheckIcon}>{empty[1]}</Empty>
      ) : (
        <List>
          {(data || []).map((item) => (
            <FindingRow key={item.recommendation_id} item={item} onOpen={() => setOpen(item)} onAct={(mode) => setActing({ item, mode })} />
          ))}
        </List>
      )}
      <FindingSheet item={open} onClose={() => setOpen(null)} onAct={(mode) => open && setActing({ item: open, mode })} />
      <DecideDialog acting={acting} onClose={() => setActing(null)} onDone={() => (setActing(null), setOpen(null))} />
    </div>
  );
}

function FindingRow({ item, onOpen, onAct }: { item: Recommendation; onOpen: () => void; onAct: (mode: "accept" | "dismiss") => void }) {
  const [label, tone] = STATUS[item.status] ?? [item.status, ""];
  const live = item.status === "OPEN";
  return (
    <li className="relative flex items-start gap-4 px-5 py-4">
      <span className={cn("absolute inset-y-3 left-0 w-1 rounded-r-full", live ? SEVERITY_BAR[item.severity] : "bg-signal/40")} aria-hidden />
      <button type="button" onClick={onOpen} className="min-w-0 flex-1 space-y-1.5 text-start">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={SEVERITY_TONE[item.severity]}>{item.severity} severity</StatusBadge>
          <span className="bg-muted text-muted-foreground rounded-md px-2 py-0.5 text-[11px] font-medium">{KIND_LABEL[item.kind] ?? item.kind}</span>
          {!live && <StatusBadge tone={tone}>{label}</StatusBadge>}
        </div>
        <h3 className="font-semibold">{item.title}</h3>
        <p className="text-muted-foreground line-clamp-2 text-sm">{item.explanation}</p>
        <p className="text-faint flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {item.explained_by === "model" && <span className="inline-flex items-center gap-1"><SparklesIcon className="size-3" /> worded by the local model from the rule's facts</span>}
          {item.created_at && <span>found {minutesAgo(item.created_at)}</span>}
          {!live && item.decided_by_name && <span>{item.status === "AUTO_APPLIED" ? "fixed by" : "decided by"} {item.decided_by_name}</span>}
          {item.decision_note && <span>“{item.decision_note}”</span>}
        </p>
      </button>
      {live && (
        <div className="flex shrink-0 items-center gap-2">
          {item.can_act ? (
            <>
              <Button size="sm" variant="ghost" className="rounded-full" onClick={() => onAct("dismiss")}>Dismiss</Button>
              <Button size="sm" className="rounded-full" onClick={() => onAct("accept")}>{item.action_label}</Button>
            </>
          ) : (
            <Button size="sm" variant="ghost" className="rounded-full" onClick={onOpen}>Details</Button>
          )}
        </div>
      )}
    </li>
  );
}

function FindingSheet({ item, onClose, onAct }: { item: Recommendation | null; onClose: () => void; onAct: (mode: "accept" | "dismiss") => void }) {
  const facts = Object.entries(item?.evidence || {}).filter(([key]) => key !== "conflicting_grants");
  return (
    <Sheet open={item !== null} onOpenChange={(next) => !next && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        {item && (
          <>
            <SheetHeader className="gap-2 border-b px-6 pt-6 pb-5">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge tone={SEVERITY_TONE[item.severity]}>{item.severity} severity</StatusBadge>
                <StatusBadge tone={(STATUS[item.status] ?? ["", ""])[1]}>{(STATUS[item.status] ?? [item.status])[0]}</StatusBadge>
              </div>
              <SheetTitle className="font-display text-xl leading-snug">{item.title}</SheetTitle>
              <SheetDescription>{KIND_LABEL[item.kind] ?? item.kind} · recommended action: {item.action_label.toLowerCase()}</SheetDescription>
            </SheetHeader>
            <div className="grid gap-6 px-6 pb-8">
              <section className="grid gap-2">
                <h4 className="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Why</h4>
                <p className="text-sm leading-relaxed">{item.explanation}</p>
                {item.explained_by === "model" && (
                  <p className="text-faint text-xs leading-relaxed">
                    Worded by the local model from the facts below. The rule's own words: “{item.summary}”
                  </p>
                )}
              </section>
              <section className="grid gap-2">
                <h4 className="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Evidence</h4>
                <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-2 text-sm">
                  {facts.map(([key, value]) => (
                    <Fact key={key} name={FACT_NAMES[key] ?? key}>{shownFact(value)}</Fact>
                  ))}
                  {item.grant_id && <Fact name="Grant">{<code className="text-xs">{item.grant_id}</code>}</Fact>}
                </dl>
              </section>
              {item.status !== "OPEN" && (
                <section className="grid gap-2">
                  <h4 className="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Decision</h4>
                  <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-2 text-sm">
                    <Fact name="By">{item.decided_by_name || "–"}</Fact>
                    <Fact name="When">{when(item.decided_at)}</Fact>
                    {item.decision_note && <Fact name="Note">{item.decision_note}</Fact>}
                    {item.outcome && Object.entries(item.outcome).map(([key, value]) => <Fact key={key} name={key}>{shownFact(value)}</Fact>)}
                  </dl>
                </section>
              )}
              {item.status === "OPEN" && item.can_act && (
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" onClick={() => onAct("accept")}>{item.action_label}</Button>
                  <Button size="sm" variant="outline" onClick={() => onAct("dismiss")}>Dismiss with a reason</Button>
                </div>
              )}
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

function DecideDialog({ acting, onClose, onDone }: { acting: { item: Recommendation; mode: "accept" | "dismiss" } | null; onClose: () => void; onDone: () => void }) {
  const { refresh } = useSession();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const item = acting?.item;
  const dismissing = acting?.mode === "dismiss";
  const submit = async () => {
    if (!item) return;
    setBusy(true);
    setProblem(null);
    try {
      const path = `/governance/recommendations/${item.recommendation_id}/${dismissing ? "dismiss" : "accept"}`;
      const reply = await postJson<{ status: string; error?: string }>(path, dismissing ? { reason: text } : { note: text });
      if (reply.status === "FAILED") {
        setProblem(`It could not be applied: ${reply.error ?? "unknown error"}`);
        refresh();
        return;
      }
      setText("");
      refresh();
      onDone();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={acting !== null} onOpenChange={(next) => !next && (onClose(), setProblem(null), setText(""))}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{dismissing ? "Dismiss this recommendation" : item?.action_label}</DialogTitle>
          <DialogDescription>{item?.title}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-2">
          <Label htmlFor="governance-note">{dismissing ? "Reason (kept in the audit log)" : "Note (optional; the holder is told when access changes)"}</Label>
          <Textarea id="governance-note" value={text} maxLength={1000} onChange={(event) => setText(event.target.value)} placeholder={dismissing ? "Known exception: break-glass account" : "No longer on the finance project"} />
        </div>
        <ErrorText>{problem}</ErrorText>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button disabled={busy || (dismissing && text.trim().length < MIN_REASON)} variant={dismissing ? "outline" : "default"} onClick={submit}>
            {dismissing ? "Dismiss" : item?.action_label}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ProgressBar({ progress }: { progress: Progress }) {
  const part = (count: number) => `${progress.total ? (count / progress.total) * 100 : 0}%`;
  return (
    <div className="grid gap-1.5">
      <div className="bg-muted flex h-2 overflow-hidden rounded-full" role="img" aria-label={`${progress.decided} of ${progress.total} reviewed`}>
        <span className="bg-signal" style={{ width: part(progress.keep) }} />
        <span className="bg-waiting" style={{ width: part(progress.read) }} />
        <span className="bg-destructive" style={{ width: part(progress.revoke) }} />
      </div>
      <span className="text-faint text-xs tabular-nums">
        {progress.decided} of {progress.total} reviewed · {progress.keep} kept · {progress.read} to read · {progress.revoke} revoked
      </span>
    </div>
  );
}

function Reviews({ reviews, canStart }: { reviews: Review[] | null; canStart: boolean }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  if (openId) return <ReviewDetail reviewId={openId} onBack={() => setOpenId(null)} />;
  return (
    <div className="grid gap-4">
      {canStart && (
        <div className="flex justify-end">
          <Button size="sm" className="rounded-full" onClick={() => setStarting(true)}><PlusIcon /> Start a review</Button>
        </div>
      )}
      {reviews && !reviews.length ? (
        <Empty title="No access reviews yet" icon={ClipboardCheckIcon}>
          {canStart ? "Start one to have each manager certify their team's access before a deadline." : "When a security lead starts a review, your team's grants appear here."}
        </Empty>
      ) : (
        <List>
          {(reviews || []).map((review) => (
            <li key={review.review_id}>
              <button type="button" onClick={() => setOpenId(review.review_id)} className="hover:bg-foreground/[0.02] grid w-full gap-3 px-5 py-4 text-start md:grid-cols-[1fr_18rem] md:items-center">
                <div className="grid gap-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="font-semibold">{review.name}</h3>
                    <StatusBadge tone={review.status === "OPEN" ? "warn" : "good"}>{review.status === "OPEN" ? "In progress" : "Closed"}</StatusBadge>
                    {review.waiting_on_me ? <StatusBadge tone="warn">{review.waiting_on_me} waiting on you</StatusBadge> : null}
                  </div>
                  <p className="text-faint flex flex-wrap gap-x-3 text-xs">
                    <span>{review.department || "All departments"}</span>
                    <span className="inline-flex items-center gap-1"><CalendarClockIcon className="size-3" /> {review.status === "OPEN" ? "due" : "closed"} {when(review.status === "OPEN" ? review.deadline : review.closed_at)}</span>
                    <span>{review.auto_revoke ? "unreviewed access is revoked" : "unreviewed access is reported"}</span>
                    <span>started by {review.created_by}</span>
                  </p>
                </div>
                <ProgressBar progress={review.progress} />
              </button>
            </li>
          ))}
        </List>
      )}
      <StartReviewDialog open={starting} onClose={() => setStarting(false)} />
    </div>
  );
}

function StartReviewDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { refresh } = useSession();
  const [name, setName] = useState(`Q${Math.floor(new Date().getMonth() / 3) + 1} access review`);
  const [department, setDepartment] = useState("all");
  const [days, setDays] = useState("14");
  const [autoRevoke, setAutoRevoke] = useState(true);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const start = async () => {
    setBusy(true);
    setProblem(null);
    try {
      await postJson("/governance/reviews", { name, department: department === "all" ? null : department, days: Number(days), auto_revoke: autoRevoke });
      refresh();
      onClose();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Start an access review</DialogTitle>
          <DialogDescription>Each person's manager certifies their live grants. People without a manager go to the security leads.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <div className="grid gap-2">
            <Label htmlFor="review-name">Name</Label>
            <Input id="review-name" value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-2">
              <Label>Scope</Label>
              <Select value={department} onValueChange={setDepartment}>
                <SelectTrigger aria-label="Scope"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All departments</SelectItem>
                  {DEPARTMENTS.map((item) => <SelectItem key={item} value={item}>{item}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="grid gap-2">
              <Label>Deadline</Label>
              <Select value={days} onValueChange={setDays}>
                <SelectTrigger aria-label="Deadline"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {["1", "7", "14", "30"].map((value) => <SelectItem key={value} value={value}>in {value} day{value === "1" ? "" : "s"}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          <label className="flex items-start gap-2.5 text-sm">
            <Checkbox checked={autoRevoke} onCheckedChange={(value) => setAutoRevoke(value === true)} className="mt-0.5" />
            <span>Revoke anything nobody certified by the deadline<span className="text-faint block text-xs">Otherwise it is reported and left in place.</span></span>
          </label>
        </div>
        <ErrorText>{problem}</ErrorText>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button disabled={busy || name.trim().length < 3} onClick={start}>Start review</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ReviewDetail({ reviewId, onBack }: { reviewId: string; onBack: () => void }) {
  const { refresh } = useSession();
  const { data, error } = usePolled(() => api<{ review: Review & { progress: Progress }; items: ReviewItem[]; can_close: boolean }>(`/governance/reviews/${reviewId}`), [reviewId]);
  const [show, setShow] = useState<"pending" | "all">("pending");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const items = useMemo(() => (data?.items || []).filter((item) => show === "all" || item.decision === null), [data, show]);
  const people = useMemo(() => {
    const groups = new Map<string, ReviewItem[]>();
    items.forEach((item) => groups.set(item.holder_id, [...(groups.get(item.holder_id) || []), item]));
    return [...groups.values()];
  }, [items]);
  const decidable = items.filter((item) => item.can_decide);
  const chosen = decidable.filter((item) => picked.has(item.item_id));
  const decide = async (ids: string[], decision: "keep" | "revoke" | "read", reason: string) => {
    setBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      const reply = await postJson<{ decided: number; results: { outcome: string }[] }>(`/governance/reviews/${reviewId}/decisions`, { item_ids: ids, decision, note: reason });
      const failed = reply.results.filter((result) => result.outcome.startsWith("not applied"));
      setNotice(`${reply.decided} decision${reply.decided === 1 ? "" : "s"} recorded${failed.length ? `; ${failed.length} could not be applied` : ""}.`);
      setPicked(new Set());
      setNote("");
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const close = async () => {
    setBusy(true);
    try {
      await postJson(`/governance/reviews/${reviewId}/close`);
      setNotice("Closing. Unreviewed grants are handled as the review says.");
      setTimeout(refresh, 3000);
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const review = data?.review;
  const needsReason = note.trim().length < MIN_REASON;
  return (
    <div className="grid gap-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <button type="button" onClick={onBack} className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-xs"><ArrowLeftIcon className="size-3.5" /> All reviews</button>
          <h2 className="font-display text-xl font-[560]">{review?.name ?? "…"}</h2>
          {review && (
            <p className="text-faint text-xs">
              {review.department || "All departments"} · {review.status === "OPEN" ? `due ${when(review.deadline)}` : `closed ${when(review.closed_at)}`} · {review.auto_revoke ? "unreviewed access is revoked at the deadline" : "unreviewed access is reported"}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Filter value={show} onChange={setShow} options={[["pending", "To review"], ["all", "All"]]} />
          {data?.can_close && <Button size="sm" variant="outline" className="rounded-full" disabled={busy} onClick={close}>Close review now</Button>}
        </div>
      </div>
      {review && <div className="max-w-md"><ProgressBar progress={review.progress} /></div>}
      {notice && <p role="status" className="text-primary text-sm">{notice}</p>}
      <ErrorText>{error || problem}</ErrorText>
      {decidable.length > 0 && (
        <div className="bg-card sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-2xl border px-4 py-3">
          <label className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={chosen.length > 0 && chosen.length === decidable.length ? true : chosen.length ? "indeterminate" : false}
              onCheckedChange={(value) => setPicked(value === true ? new Set(decidable.map((item) => item.item_id)) : new Set())}
              aria-label="Select all"
            />
            {chosen.length ? `${chosen.length} selected` : "Select all"}
          </label>
          <input
            className="bg-card placeholder:text-faint focus:border-ring h-9 min-w-48 flex-1 rounded-full border px-4 text-sm outline-none transition-colors"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            maxLength={1000}
            placeholder="Reason (needed to revoke or change to read)"
            aria-label="Reason"
          />
          <Button size="sm" variant="outline" className="rounded-full" disabled={busy || !chosen.length} onClick={() => decide(chosen.map((item) => item.item_id), "keep", note)}>Keep</Button>
          <Button size="sm" variant="outline" className="rounded-full" disabled={busy || !chosen.length || needsReason || chosen.some((item) => item.role !== "write")} onClick={() => decide(chosen.map((item) => item.item_id), "read", note)}>Change to read</Button>
          <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive rounded-full" disabled={busy || !chosen.length || needsReason} onClick={() => decide(chosen.map((item) => item.item_id), "revoke", note)}>Revoke</Button>
        </div>
      )}
      {data && !items.length ? (
        <Empty title={show === "pending" ? "Nothing left to review" : "No grants in this review"} icon={CheckCheckIcon}>
          {show === "pending" ? "Every grant you can see here has a decision." : "This review has no grants you can see."}
        </Empty>
      ) : (
        <div className="grid gap-3">
          {people.map((rows) => (
            <section key={rows[0].holder_id} className="bg-card overflow-hidden rounded-2xl border">
              <header className="flex items-center justify-between gap-3 border-b px-5 py-3">
                <div>
                  <h3 className="font-semibold">{rows[0].holder_name}</h3>
                  <p className="text-faint text-xs">{rows[0].department || "No department"} · reviewer {rows[0].reviewer_name}</p>
                </div>
                <span className="text-faint text-xs">{rows.length} grant{rows.length === 1 ? "" : "s"}</span>
              </header>
              <ul className="divide-y">
                {rows.map((item) => (
                  <ReviewRow
                    key={item.item_id}
                    item={item}
                    picked={picked.has(item.item_id)}
                    busy={busy}
                    onPick={(value) => setPicked((current) => {
                      const next = new Set(current);
                      if (value) next.add(item.item_id);
                      else next.delete(item.item_id);
                      return next;
                    })}
                    onKeep={() => decide([item.item_id], "keep", "")}
                  />
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

function ReviewRow({ item, picked, busy, onPick, onKeep }: { item: ReviewItem; picked: boolean; busy: boolean; onPick: (value: boolean) => void; onKeep: () => void }) {
  const decided = item.decision ? DECISION[item.decision] : null;
  return (
    <li className="flex flex-wrap items-center gap-3 px-5 py-3">
      {item.can_decide ? <Checkbox checked={picked} onCheckedChange={(value) => onPick(value === true)} aria-label={`Select ${item.system}`} /> : <span className="size-4" />}
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{item.system} <span className={cn("ms-1 rounded-md px-1.5 py-0.5 text-[11px]", item.role === "write" ? "bg-waiting/10 text-waiting" : "bg-muted text-muted-foreground")}>{item.role}</span></p>
        <p className="text-faint text-xs">granted {when(item.granted_at)} · {item.expires_at ? `ends ${when(item.expires_at)}` : "no end date"}</p>
      </div>
      {decided ? (
        <div className="grid justify-items-end gap-0.5 text-end">
          <StatusBadge tone={decided[1]}>{decided[0]}</StatusBadge>
          <span className="text-faint max-w-64 truncate text-xs">{[item.decided_by, item.note, item.outcome].filter(Boolean).join(" · ")}</span>
        </div>
      ) : item.can_decide ? (
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="outline" className="rounded-full" disabled={busy} onClick={onKeep}>Keep</Button>
          <span className="text-faint text-xs">or select to revoke</span>
        </div>
      ) : (
        <span className="text-faint text-xs">waiting on {item.reviewer_name}</span>
      )}
    </li>
  );
}

function AuditTrail() {
  const [days, setDays] = useState<"7" | "30" | "90">("30");
  const { data, error } = usePolled(() => api<AuditRow[]>(`/governance/audit?days=${days}`), [days]);
  const [problem, setProblem] = useState<string | null>(null);
  const download = async () => {
    setProblem(null);
    try {
      const blob = await apiBlob(`/governance/audit.csv?days=${days}`);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = `antara-governance-audit-${days}d.csv`;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (failure) {
      setProblem((failure as Error).message);
    }
  };
  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-muted-foreground text-sm">Every recommendation, review decision and access change, newest first.</p>
        <div className="flex items-center gap-2">
          <Filter value={days} onChange={setDays} options={[["7", "7 days"], ["30", "30 days"], ["90", "90 days"]]} />
          <Button size="sm" variant="outline" className="rounded-full" onClick={download}><DownloadIcon /> Export CSV</Button>
        </div>
      </div>
      <ErrorText>{error || problem}</ErrorText>
      {data && !data.length ? (
        <Empty title="Nothing in this window" icon={ScrollTextIcon}>Governance and access events appear here as they happen.</Empty>
      ) : (
        <div className="bg-card overflow-x-auto rounded-2xl border">
          <table className="w-full text-sm">
            <thead className="text-muted-foreground border-b text-start text-xs">
              <tr>
                <th className="px-4 py-2.5 text-start font-medium">When</th>
                <th className="px-4 py-2.5 text-start font-medium">Who</th>
                <th className="px-4 py-2.5 text-start font-medium">What</th>
                <th className="px-4 py-2.5 text-start font-medium">Detail</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {(data || []).slice(0, 300).map((row) => (
                <tr key={row.audit_id}>
                  <td className="text-faint px-4 py-2 whitespace-nowrap tabular-nums">{when(row.created_at)}</td>
                  <td className="px-4 py-2 whitespace-nowrap">{row.actor_id}</td>
                  <td className="px-4 py-2 whitespace-nowrap"><code className="text-xs">{row.action}</code></td>
                  <td className="text-muted-foreground max-w-md truncate px-4 py-2 text-xs">{auditDetail(row.detail)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function auditDetail(detail: Record<string, unknown>): string {
  return Object.entries(detail || {})
    .filter(([, value]) => value !== null && value !== "" && typeof value !== "object")
    .map(([key, value]) => `${key}: ${value}`)
    .join(" · ");
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{name}</dt>
      <dd className="break-words">{children}</dd>
    </>
  );
}
