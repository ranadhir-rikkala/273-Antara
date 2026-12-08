import { KeyRoundIcon } from "lucide-react";
import { useState } from "react";
import { Empty, ErrorText, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api, postJson } from "@/lib/api";
import { leaseText, waitedFor } from "@/lib/antara";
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
};

const RISK_TONE: Record<string, Tone> = { low: "good", medium: "warn", high: "bad" };

export function useApprovals() {
  const { has } = useSession();
  return usePolled(has("managers", "security-leads") ? () => api<Approval[]>("/approvals") : null);
}

export function ApprovalsPage() {
  const { data: items, error } = useApprovals();
  return (
    <Page>
      <PageHeader eyebrow="Teams" title="Approvals" />
      <ErrorText>{error}</ErrorText>
      {items && !items.length ? (
        <Empty title="Nothing is waiting for you">New access requests for your team appear here.</Empty>
      ) : (
        <div className="grid gap-3">
          {(items || []).map((item) => (
            <ApprovalCard key={item.approval_id} item={item} />
          ))}
        </div>
      )}
    </Page>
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
            {item.risk && <StatusBadge tone={RISK_TONE[item.risk] ?? ""}>{item.risk} risk</StatusBadge>}
            {item.escalated && <StatusBadge tone="warn">escalated</StatusBadge>}
          </div>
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
          <p className="text-faint flex flex-wrap gap-x-3 text-xs">
            {item.created_at && <span>Waiting {waitedFor(item.created_at)}</span>}
            {item.lasts_seconds ? <span>If approved, access lasts {leaseText(item.lasts_seconds)} and is then removed automatically</span> : null}
          </p>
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
        <Button className="rounded-full" disabled={busy} onClick={() => decide(true)}>Approve</Button>
        {problem && <ErrorText>{problem}</ErrorText>}
      </div>
    </article>
  );
}
