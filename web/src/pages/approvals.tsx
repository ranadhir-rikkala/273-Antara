import { BriefcaseIcon, HourglassIcon, KeyRoundIcon, PlaneIcon, TimerIcon, UserCogIcon, UsersIcon, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { ApprovalHistory, ApprovalStepper, currentStep, SlaCountdown, type ChainView } from "@/components/approval-timeline";
import { Num, RiskMark, toneText } from "@/components/num";
import { McpConnect } from "@/components/mcp-connect";
import { Empty, ErrorText, Page, PageHeader, StatusBadge } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api, postJson } from "@/lib/api";
import { DATE_TIME, leaseText } from "@/lib/antara";
import { askLine, holderNow, leaseAsked, leaseBody, leaseChoices, leaseOption, peerLine, slaHours, type Peers } from "@/lib/approvals";
import { remaining } from "@/lib/numerals";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type Approval = {
  approval_id: string;
  requester_id: string;
  role: string;
  system: string;
  reason?: string | null;
  created_at?: string | null;
  lasts_seconds?: number | null;
  cap_seconds?: number | null;
  requested_seconds?: number | null;
  lease_choices?: number[] | null;
  requester?: { name: string; title?: string | null; department?: string | null } | null;
  holds?: { role: string; expires_at?: string | null }[];
  peers?: Peers | null;
  escalated?: boolean;
  approver_id?: string | null;
  approver_group?: string | null;
  risk?: string | null;
  target?: string | null;
  route_note?: string | null;
  step?: number | null;
  total?: number | null;
  chain?: ChainView | null;
};

type RoleChangeItem = {
  change_id: string;
  user_id: string;
  add: string[];
  remove: string[];
  reason: string;
  requested_by: string;
  status: string;
  created_at?: string | null;
  can_decide: boolean;
  chain?: ChainView | null;
  step?: number | null;
  total?: number | null;
};

type Delegation = { delegator_id: string; delegate_id: string; delegate_name?: string; delegator_name?: string; reason?: string | null; ends_at: string };
type DelegationView = { delegation: Delegation | null; acting_for: Delegation[]; peers: { user_id: string; display_name: string; title?: string | null }[] };

export const APPROVAL_SLA_SECONDS = 4 * 3600;

export function waitedSeconds(created: string | null | undefined, now = Date.now()): number | null {
  return created ? Math.max(0, (now - new Date(created).getTime()) / 1000) : null;
}

let slaRequest: Promise<number> | null = null;

export function useApprovalSla(): number | null {
  const [sla, setSla] = useState<number | null>(null);
  useEffect(() => {
    let live = true;
    slaRequest ??= api<{ step_sla_seconds: number }>("/approvals/policy").then(
      (policy) => policy.step_sla_seconds,
      () => {
        slaRequest = null;
        return APPROVAL_SLA_SECONDS;
      },
    );
    slaRequest.then((value) => live && setSla(value));
    return () => {
      live = false;
    };
  }, []);
  return sla;
}

export function Waited({ created }: { created: string | null | undefined }) {
  const sla = useApprovalSla();
  const waited = waitedSeconds(created);
  if (waited == null) return null;
  const deadline = sla ? remaining(sla - waited, sla / 4) : null;
  const tone = deadline && deadline.tone !== "good" ? deadline.tone : "neutral";
  const label = deadline?.state === "breached" ? "Past the approval SLA" : deadline?.state === "soon" ? "Approval SLA ends soon" : "Waiting";
  return (
    <span className="inline-flex items-center gap-1" title={sla ? `Decide within ${slaHours(sla)}` : undefined}>
      <HourglassIcon className={cn("size-3.5 shrink-0", toneText(tone))} role="img" aria-label={label} />
      Waiting <Num value={waited} kind="duration" tone={tone === "neutral" ? undefined : tone} />
    </span>
  );
}

export function useApprovals() {
  const { has } = useSession();
  return usePolled(has("managers", "security-leads") ? () => api<Approval[]>("/approvals") : null);
}

function useRoleChanges(approver: boolean) {
  const { data } = usePolled(approver ? () => api<{ changes: RoleChangeItem[] }>("/directory") : null);
  return (data?.changes || []).filter((change) => change.status === "PENDING" && change.can_decide);
}

export function ApprovalsPage() {
  const { data: items, error } = useApprovals();
  const { has } = useSession();
  const approver = has("managers", "security-leads");
  const roleChanges = useRoleChanges(approver);
  return (
    <Page>
      <PageHeader eyebrow="Teams" title="Approvals">
        <McpConnect label="Approve from your AI assistant (MCP)" approvals />
      </PageHeader>
      <ErrorText>{error}</ErrorText>
      {approver && <AwayPanel />}
      {items && !items.length && !roleChanges.length ? (
        <Empty title="Nothing is waiting for you">New access requests for your team appear here.</Empty>
      ) : (
        <div className="grid gap-3">
          {roleChanges.map((change) => (
            <RoleChangeCard key={change.change_id} change={change} />
          ))}
          {(items || []).map((item) => (
            <ApprovalCard key={item.approval_id} item={item} />
          ))}
        </div>
      )}
    </Page>
  );
}

function StepBadge({ step, total }: { step?: number | null; total?: number | null }) {
  if (!step || !total || total < 2) return null;
  return (
    <StatusBadge tone="" className="step">
      Step {step} of {total}
    </StatusBadge>
  );
}

function ApprovalCard({ item }: { item: Approval }) {
  const { refresh } = useSession();
  const choices = leaseChoices(item.lasts_seconds, item.lease_choices);
  const [lease, setLease] = useState(String(item.lasts_seconds || ""));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const step = currentStep(item.chain);

  const decide = async (approved: boolean) => {
    setBusy(true);
    setProblem(null);
    try {
      const choice: Record<string, unknown> = { approved, comment: note.trim() };
      if (approved && choices.length) Object.assign(choice, leaseBody(Number(lease)));
      await postJson(`/approvals/${item.approval_id}/decision`, choice);
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
      setBusy(false);
    }
  };

  return (
    <article className="inbox-item bg-card/60 rounded-2xl border">
      <div className="flex gap-4 px-5 pt-5">
        <span className="bg-accent flex size-9 shrink-0 items-center justify-center rounded-full">
          <KeyRoundIcon className="size-4" />
        </span>
        <div className="min-w-0 flex-1 space-y-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 className="font-semibold">{askLine(item.requester?.name || item.requester_id, item.role, item.target || item.system)}</h3>
            {item.risk && <RiskMark level={item.risk} />}
            <StepBadge step={item.step} total={item.total} />
            {item.escalated && <StatusBadge tone="warn">escalated</StatusBadge>}
          </div>
          {item.chain && item.chain.steps.length > 1 && <ApprovalStepper chain={item.chain} />}
          <RequesterContext item={item} />
          <RoutedTo item={item} />
          {item.reason ? (
            <blockquote className="text-muted-foreground border-s-2 ps-3 text-sm leading-relaxed">{item.reason}</blockquote>
          ) : (
            <p className="text-faint text-sm">No reason given</p>
          )}
          <p className="text-faint flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {step?.due_at ? <SlaCountdown step={step} /> : <Waited created={item.created_at} />}
            {item.lasts_seconds ? <span>If approved, access lasts {leaseText(item.lasts_seconds)} and is then removed automatically</span> : null}
            {item.requested_seconds && item.cap_seconds && item.requested_seconds > item.cap_seconds ? (
              <span>
                Asked for {leaseText(item.requested_seconds)}; policy allows {leaseText(item.cap_seconds)}
              </span>
            ) : null}
          </p>
          {item.chain && <ApprovalHistory chain={item.chain} requester={item.requester_id} requestedAt={item.created_at} />}
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2 border-t px-5 py-3">
        <input
          className="note bg-card placeholder:text-faint focus:border-ring h-9 min-w-48 flex-1 rounded-full border px-4 text-sm outline-none transition-colors"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          maxLength={500}
          placeholder="Note to the requester (say why if you deny)"
          aria-label="Note to the requester"
        />
        {choices.length > 1 && (
          <Select value={lease} onValueChange={setLease}>
            <SelectTrigger className="lease h-9 w-auto min-w-40 rounded-full" aria-label="Approve for">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {choices.map((value) => (
                <SelectItem key={value} value={String(value)}>
                  {leaseOption(value, item.lasts_seconds, item.requested_seconds)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <Button variant="ghost" className="text-destructive hover:text-destructive rounded-full" disabled={busy} onClick={() => decide(false)}>Deny</Button>
        <Button className="rounded-full" disabled={busy} onClick={() => decide(true)}>{step && step.position < step.total ? "Approve step" : "Approve"}</Button>
        {problem && <ErrorText>{problem}</ErrorText>}
      </div>
    </article>
  );
}

function RoutedTo({ item }: { item: Approval }) {
  const step = currentStep(item.chain);
  const moved = !!step && (step.escalation_level || 0) > 0;
  if (!step && !item.route_note) return null;
  const first = step?.approver_name || step?.approver_id || item.approver_group || "the first approver";
  const now = step ? holderNow(step) : item.approver_id || item.approver_group || "managers";
  return (
    <p className="text-muted-foreground text-xs">
      {moved ? (
        <>
          <span className="text-waiting font-medium">Escalated to {now}</span> · {first} did not decide in time
        </>
      ) : (
        <>
          Routed to {now}
          {item.route_note ? ` · ${item.route_note}` : ""}
        </>
      )}
    </p>
  );
}

type Fact = { key: string; icon: LucideIcon; text: string; strong?: boolean };

function requesterFacts(item: Approval): Fact[] {
  const facts: Fact[] = [];
  if (item.lasts_seconds) facts.push({ key: "lease", icon: TimerIcon, text: leaseAsked(item.lasts_seconds, item.requested_seconds), strong: true });
  const who = [item.requester?.title, item.requester?.department].filter(Boolean).join(" · ");
  if (who) facts.push({ key: "who", icon: BriefcaseIcon, text: who });
  if (item.holds) {
    const held = item.holds.map((grant) => `${grant.role} ${grant.expires_at ? `until ${DATE_TIME.format(new Date(grant.expires_at))}` : "with no end date"}`);
    facts.push({ key: "holds", icon: KeyRoundIcon, text: held.length ? `Already holds ${held.join(" and ")}` : "No current access to it", strong: held.length > 0 });
  }
  const peers = peerLine(item.peers, item.role);
  if (peers) facts.push({ key: "peers", icon: UsersIcon, text: peers });
  return facts;
}

function RequesterContext({ item }: { item: Approval }) {
  const facts = requesterFacts(item);
  if (!facts.length) return null;
  return (
    <ul className="context bg-muted/40 grid gap-x-5 gap-y-1.5 rounded-xl border px-3.5 py-2.5 text-xs sm:grid-cols-2" aria-label="About this request">
      {facts.map((fact) => (
        <li key={fact.key} className={cn("flex items-center gap-1.5", fact.strong ? "text-foreground" : "text-muted-foreground")}>
          <fact.icon className="text-faint size-3.5 shrink-0" aria-hidden />
          {fact.text}
        </li>
      ))}
    </ul>
  );
}

function RoleChangeCard({ change }: { change: RoleChangeItem }) {
  const { refresh } = useSession();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const step = currentStep(change.chain);
  const asks = [change.add.length ? `add ${change.add.join(", ")}` : "", change.remove.length ? `remove ${change.remove.join(", ")}` : ""].filter(Boolean).join(" and ");

  const decide = async (approve: boolean) => {
    setBusy(true);
    setProblem(null);
    try {
      await postJson(`/directory/role-changes/${change.change_id}/decision`, { approve });
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
      setBusy(false);
    }
  };

  return (
    <article className="inbox-item role-change bg-card/60 rounded-2xl border">
      <div className="flex gap-4 px-5 pt-5">
        <span className="bg-accent flex size-9 shrink-0 items-center justify-center rounded-full">
          <UserCogIcon className="size-4" />
        </span>
        <div className="min-w-0 flex-1 space-y-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 className="font-semibold">
              {change.requested_by} asks to {asks || "change roles"} for {change.user_id}
            </h3>
            <StatusBadge tone="">role change</StatusBadge>
            <StepBadge step={change.step} total={change.total} />
          </div>
          {change.chain && change.chain.steps.length > 1 && <ApprovalStepper chain={change.chain} />}
          <blockquote className="text-muted-foreground border-s-2 ps-3 text-sm leading-relaxed">{change.reason}</blockquote>
          <p className="text-faint flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {step?.due_at ? <SlaCountdown step={step} /> : <Waited created={change.created_at} />}
          </p>
          {change.chain && <ApprovalHistory chain={change.chain} requester={change.requested_by} requestedAt={change.created_at} />}
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t px-5 py-3">
        {problem && <ErrorText>{problem}</ErrorText>}
        <Button variant="ghost" className="text-destructive hover:text-destructive rounded-full" disabled={busy} onClick={() => decide(false)}>Deny</Button>
        <Button className="rounded-full" disabled={busy} onClick={() => decide(true)}>{step && step.position < step.total ? "Approve step" : "Approve"}</Button>
      </div>
    </article>
  );
}

function AwayPanel() {
  const { refresh } = useSession();
  const { data, error } = usePolled(() => api<DelegationView>("/approvals/delegation"));
  const [editing, setEditing] = useState(false);
  const [delegate, setDelegate] = useState("");
  const [days, setDays] = useState("7");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (!data) return error ? <ErrorText>{error}</ErrorText> : null;
  const until = (iso: string) => DATE_TIME.format(new Date(iso));

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await work();
      setEditing(false);
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const save = () =>
    act(() =>
      api("/approvals/delegation", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ delegate_id: delegate, days: Number(days), reason: reason.trim() }),
      }),
    );
  const end = () => act(() => api("/approvals/delegation", { method: "DELETE" }));

  return (
    <section className="away grid gap-2" aria-label="Out of office">
      {data.acting_for.map((entry) => (
        <p key={entry.delegator_id} className="border-primary/20 bg-primary/[0.05] flex flex-wrap items-center gap-2 rounded-xl border px-4 py-2.5 text-sm">
          <UserCogIcon className="text-primary size-4" aria-hidden />
          <span>
            You are deciding for <b className="font-medium">{entry.delegator_name || entry.delegator_id}</b> until {until(entry.ends_at)}
          </span>
          {entry.reason ? <span className="text-muted-foreground">· {entry.reason}</span> : null}
        </p>
      ))}
      {data.delegation && !editing ? (
        <div className="border-waiting/25 bg-waiting/[0.06] flex flex-wrap items-center gap-2 rounded-xl border px-4 py-2.5 text-sm">
          <PlaneIcon className="text-waiting size-4" aria-hidden />
          <span className="flex-1">
            You are away. New approvals go to <b className="font-medium">{data.delegation.delegate_name || data.delegation.delegate_id}</b> until {until(data.delegation.ends_at)}
          </span>
          <Button variant="ghost" size="sm" className="rounded-full" disabled={busy} onClick={() => setEditing(true)}>Change</Button>
          <Button variant="outline" size="sm" className="rounded-full" disabled={busy} onClick={end}>I'm back</Button>
        </div>
      ) : editing ? (
        <div className="bg-card/60 flex flex-wrap items-center gap-2 rounded-xl border px-4 py-3 text-sm">
          <PlaneIcon className="text-muted-foreground size-4" aria-hidden />
          <span>While I'm away, send my approvals to</span>
          <Select value={delegate} onValueChange={setDelegate}>
            <SelectTrigger className="delegate h-9 w-52 rounded-full" aria-label="Hand approvals to">
              <SelectValue placeholder="Pick a peer" />
            </SelectTrigger>
            <SelectContent>
              {data.peers.map((peer) => (
                <SelectItem key={peer.user_id} value={peer.user_id}>
                  {peer.display_name}
                  {peer.title ? ` · ${peer.title}` : ""}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span>for</span>
          <Select value={days} onValueChange={setDays}>
            <SelectTrigger className="days h-9 w-28 rounded-full" aria-label="Days away">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {[1, 2, 3, 5, 7, 14, 30].map((value) => (
                <SelectItem key={value} value={String(value)}>{value} day{value === 1 ? "" : "s"}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <input
            className="bg-card placeholder:text-faint focus:border-ring h-9 min-w-40 flex-1 rounded-full border px-4 text-sm outline-none transition-colors"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={500}
            placeholder="Reason (optional)"
            aria-label="Reason for handing over"
          />
          <Button variant="ghost" size="sm" className="rounded-full" disabled={busy} onClick={() => setEditing(false)}>Cancel</Button>
          <Button size="sm" className="rounded-full" disabled={busy || !delegate} onClick={save}>Hand over</Button>
        </div>
      ) : (
        <div className="flex justify-end">
          <Button variant="ghost" size="sm" className="text-muted-foreground rounded-full" disabled={!data.peers.length} onClick={() => setEditing(true)}>
            <PlaneIcon className="size-3.5" aria-hidden />
            Out of office? Hand over your approvals
          </Button>
        </div>
      )}
      {problem && <ErrorText>{problem}</ErrorText>}
    </section>
  );
}
