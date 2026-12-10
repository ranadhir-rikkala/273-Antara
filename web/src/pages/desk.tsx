import { HeadsetIcon, UserRoundIcon } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { StatusIcon, toneText } from "@/components/num";
import { ErrorText, Filter, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { usePeopleNames } from "@/components/person";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api, postJson } from "@/lib/api";
import { DATE_TIME, minutesAgo } from "@/lib/antara";
import { remaining } from "@/lib/numerals";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type Ticket = {
  ticket_id: string;
  reference: string;
  title: string;
  priority: string;
  status: "OPEN" | "IN_PROGRESS" | "RESOLVED";
  requester_id: string;
  assignee_id?: string | null;
  created_at?: string;
  due_at: string;
  overdue?: boolean;
  description?: string;
  comments?: { author_id: string; created_at: string; text: string }[];
};

const DESK_STATUS: Record<string, string> = { OPEN: "Open", IN_PROGRESS: "In progress", RESOLVED: "Resolved" };
const DESK_TONE: Record<string, Tone> = { OPEN: "warn", IN_PROGRESS: "", RESOLVED: "good" };

const DUE_SOON = 4 * 3600;

function Due({ ticket }: { ticket: Ticket }) {
  if (ticket.status === "RESOLVED") return <span>resolved</span>;
  const due = DATE_TIME.format(new Date(ticket.due_at));
  const left = ticket.overdue ? -1 : (new Date(ticket.due_at).getTime() - Date.now()) / 1000;
  const deadline = remaining(left, DUE_SOON);
  return (
    <span className={cn("inline-flex items-center gap-1", deadline.tone !== "good" && toneText(deadline.tone))}>
      <StatusIcon tone={deadline.tone} label={ticket.overdue ? "Past SLA" : deadline.label} className="size-3" />
      {ticket.overdue ? `overdue since ${due}` : `due ${due}`}
    </span>
  );
}

export function useDeskQueue(show: string) {
  const { has } = useSession();
  return usePolled(has("service-desk") ? () => api<Ticket[]>(`/desk/tickets?show=${show}`) : null, [show]);
}

export function DeskPage() {
  const [show, setShow] = useState<"open" | "mine" | "all">("open");
  const [selected, setSelected] = useState<string | null>(null);
  const { data: tickets, error } = useDeskQueue(show);
  const nameOf = usePeopleNames();

  return (
    <Page className="max-w-6xl">
      <PageHeader eyebrow="Teams" title="Service desk">
        <Filter value={show} onChange={setShow} options={[["open", "Open"], ["mine", "Mine"], ["all", "All"]]} />
      </PageHeader>
      <div className="grid gap-5 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.3fr)]">
        <div className="grid content-start gap-2">
          <ErrorText>{error}</ErrorText>
          {tickets && !tickets.length && <p className="text-muted-foreground rounded-2xl border border-dashed px-5 py-10 text-center text-sm">No tickets here.</p>}
          {!!tickets?.length && (
            <div className="bg-card divide-y overflow-hidden rounded-2xl border">
              {tickets.map((ticket) => (
                <button
                  key={ticket.ticket_id}
                  type="button"
                  aria-current={ticket.ticket_id === selected}
                  onClick={() => setSelected(ticket.ticket_id)}
                  className={cn(
                    "desk-row hover:bg-accent/50 relative grid w-full gap-1.5 px-4 py-3.5 text-start transition-colors",
                    ticket.ticket_id === selected && "bg-accent/70 before:bg-primary before:absolute before:inset-y-2 before:start-0 before:w-[3px] before:rounded-full",
                  )}
                >
                  <div className="flex items-start justify-between gap-3">
                    <span className="font-medium leading-snug">{ticket.title}</span>
                    <StatusBadge tone={DESK_TONE[ticket.status] || ""}>{DESK_STATUS[ticket.status] || ticket.status}</StatusBadge>
                  </div>
                  <div className="text-faint flex flex-wrap gap-x-3 text-xs">
                    <span>{ticket.reference}</span>
                    <span>{nameOf(ticket.requester_id)}</span>
                    <span>{ticket.priority} priority</span>
                    {ticket.assignee_id && <span>with {nameOf(ticket.assignee_id)}</span>}
                    <Due ticket={ticket} />
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
        <section id="desk-detail" className="bg-card flex min-h-[28rem] flex-col rounded-2xl border lg:sticky lg:top-4 lg:max-h-[calc(100svh-7rem)]">
          {selected ? (
            <TicketDetail ticketId={selected} />
          ) : (
            <div className="text-muted-foreground m-auto flex flex-col items-center gap-2 p-10 text-center text-sm">
              <HeadsetIcon className="text-faint size-5" />
              Pick a ticket from the queue.
            </div>
          )}
        </section>
      </div>
    </Page>
  );
}

function TicketDetail({ ticketId }: { ticketId: string }) {
  const { identity, refresh } = useSession();
  const nameOf = usePeopleNames();
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    setTicket(null);
    setReply("");
    setProblem(null);
    api<Ticket>(`/desk/tickets/${ticketId}`).then(setTicket, (failure: Error) => setProblem(failure.message));
  }, [ticketId]);

  const act = async (path: string, body?: unknown) => {
    setBusy(true);
    setProblem(null);
    try {
      setTicket(await postJson<Ticket>(path, body));
      setReply("");
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!ticket) return <div className="p-6"><ErrorText>{problem}</ErrorText></div>;
  const resolved = ticket.status === "RESOLVED";
  return (
    <>
      <header className="space-y-2 border-b px-6 py-5">
        <div className="text-faint flex flex-wrap gap-x-3 text-xs">
          <span>{ticket.reference}</span>
          <span>{ticket.priority} priority</span>
          <Due ticket={ticket} />
        </div>
        <h3 className="text-lg leading-snug font-semibold">{ticket.title}</h3>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <StatusBadge tone={DESK_TONE[ticket.status] || ""}>{DESK_STATUS[ticket.status] || ticket.status}</StatusBadge>
          {resolved ? (
            <span className="text-muted-foreground">{ticket.assignee_id ? `Handled by ${nameOf(ticket.assignee_id)}` : ""}</span>
          ) : (
            <Assignee ticket={ticket} busy={busy} onAssign={(assignee) => act(`/desk/tickets/${ticket.ticket_id}/assign`, { assignee })} />
          )}
        </div>
      </header>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
        <Bubble mine={false} author={nameOf(ticket.requester_id)} when={ticket.created_at}>{ticket.description || "No description"}</Bubble>
        {(ticket.comments || []).map((comment, index) => (
          <Bubble key={index} mine={comment.author_id === identity?.user} author={nameOf(comment.author_id)} when={comment.created_at}>{comment.text}</Bubble>
        ))}
      </div>
      <footer className="space-y-3 border-t p-4">
        {!resolved && (
          <textarea
            id="desk-reply"
            value={reply}
            onChange={(event) => setReply(event.target.value)}
            rows={3}
            placeholder={`Write to ${ticket.requester_id}`}
            aria-label="Reply to the requester"
            className="bg-card placeholder:text-faint focus:border-ring w-full resize-none rounded-xl border px-3.5 py-2.5 text-sm outline-none transition-colors"
          />
        )}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <ErrorText>{problem}</ErrorText>
          {resolved && <span className="text-muted-foreground me-auto text-sm">Resolved. The requester sees the last reply.</span>}
          {!resolved && ticket.assignee_id !== identity?.user && (
            <Button variant="ghost" disabled={busy} onClick={() => act(`/desk/tickets/${ticket.ticket_id}/assign`)}>Take it</Button>
          )}
          {!resolved && (
            <>
              <Button variant="outline" disabled={busy} onClick={() => act(`/desk/tickets/${ticket.ticket_id}/replies`, { text: reply, resolve: false })}>Reply</Button>
              <Button disabled={busy} onClick={() => act(`/desk/tickets/${ticket.ticket_id}/replies`, { text: reply, resolve: true })}>Reply and resolve</Button>
            </>
          )}
        </div>
      </footer>
    </>
  );
}

const UNASSIGNED = "__queue__";

/** Who holds the ticket: anyone on the desk, or nobody (back in the open queue). */
function Assignee({ ticket, busy, onAssign }: { ticket: Ticket; busy: boolean; onAssign: (assignee: string | null) => void }) {
  const { data: agents } = usePolled(() => api<string[]>("/desk/agents"));
  const nameOf = usePeopleNames();
  const options = [...new Set([...(agents || []), ...(ticket.assignee_id ? [ticket.assignee_id] : [])])].sort();
  return (
    <Select value={ticket.assignee_id ?? UNASSIGNED} onValueChange={(value) => onAssign(value === UNASSIGNED ? null : value)} disabled={busy}>
      <SelectTrigger className="assignee h-7 w-auto gap-1.5 rounded-full px-2.5 text-xs" aria-label="Assigned to">
        <UserRoundIcon className="size-3.5" />
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={UNASSIGNED}>Unassigned</SelectItem>
        {options.map((agent) => (
          <SelectItem key={agent} value={agent}>Assigned to {nameOf(agent)}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function Bubble({ mine, author, when, children }: { mine: boolean; author: string; when?: string; children: ReactNode }) {
  return (
    <div className={cn("flex flex-col gap-1", mine ? "items-end" : "items-start")}>
      <span className="text-faint px-1 text-xs">{mine ? "You" : author}{when ? `, ${minutesAgo(when)}` : ""}</span>
      <div className={cn("max-w-[88%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap", mine ? "bg-secondary rounded-br-md" : "bg-card rounded-bl-md border")}>
        {children}
      </div>
    </div>
  );
}
