import { KeyRoundIcon, PlaneIcon, UserCogIcon } from "lucide-react";
import { useState } from "react";
import { ApprovalHistory, ApprovalStepper, currentStep, SlaCountdown, type ChainView } from "@/components/approval-timeline";
import { Num, RiskMark, StatusIcon } from "@/components/num";
import { Empty, ErrorText, Page, PageHeader, StatusBadge } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api, postJson } from "@/lib/api";
import { DATE_TIME, leaseText } from "@/lib/antara";
import { remaining } from "@/lib/numerals";
import { usePolled, useSession } from "@/lib/session";

export type Approval = {
  approval_id: string;
  requester_id: string;
  role: string;
  system: string;
  reason?: string | null;
  created_at?: string | null;
  lasts_seconds?: number | null;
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

export function Waited({ created }: { created: string | null | undefined }) {
  const waited = waitedSeconds(created);
  if (waited == null) return null;
  const deadline = remaining(APPROVAL_SLA_SECONDS - waited, APPROVAL_SLA_SECONDS / 4);
  return (
    <span className="inline-flex items-center gap-1" title={`Decide within ${APPROVAL_SLA_SECONDS / 3600} h`}>
      <StatusIcon tone={deadline.tone} label={deadline.state === "breached" ? "Past the approval SLA" : deadline.label} />
      Waiting <Num value={waited} kind="duration" tone={deadline.tone} />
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
      <PageHeader eyebrow="Teams" title="Approvals" />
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
  const maxDays = (item.lasts_seconds || 0) >= 2 * 86400 ? Math.floor((item.lasts_seconds || 0) / 86400) : 0;
  const choices = [...new Set([1, 7, 14, 30, maxDays].filter((days) => days && days <= maxDays))].sort((a, b) => a - b);
  const [days, setDays] = useState(String(maxDays));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const step = currentStep(item.chain);

  const decide = async (approved: boolean) => {
    setBusy(true);
    setProblem(null);
    try {
      const choice: Record<string, unknown> = { approved, comment: note.trim() };
      if (approved && maxDays) choice.days = Number(days);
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
            <h3 className="font-semibold">{item.requester_id} wants {item.role} access to {item.target || item.system}</h3>
            {item.risk && <RiskMark level={item.risk} />}
            <StepBadge step={item.step} total={item.total} />
            {item.escalated && <StatusBadge tone="warn">escalated</StatusBadge>}
          </div>
          {item.chain && item.chain.steps.length > 1 && <ApprovalStepper chain={item.chain} />}
          {item.route_note && (
            <p className="text-muted-foreground text-xs">
              {item.approver_id ? `Routed to ${item.approver_id}` : `Routed to ${item.approver_group || "managers"}`}
              {" · "}
              {item.route_note}
            </p>
          )}
          {item.reason ? (
            <blockquote className="text-muted-foreground border-s-2 ps-3 text-sm leading-relaxed">{item.reason}</blockquote>
          ) : (
            <p className="text-faint text-sm">No reason given</p>
          )}
          <p className="text-faint flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {step?.due_at ? <SlaCountdown step={step} /> : <Waited created={item.created_at} />}
            {item.lasts_seconds ? <span>If approved, access lasts {leaseText(item.lasts_seconds)} and is then removed automatically</span> : null}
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
        {maxDays > 0 && (
          <Select value={days} onValueChange={setDays}>
            <SelectTrigger className="lease h-9 w-32 rounded-full" aria-label="Approve for">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {choices.map((value) => (
                <SelectItem key={value} value={String(value)}>for {value} day{value === 1 ? "" : "s"}</SelectItem>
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
