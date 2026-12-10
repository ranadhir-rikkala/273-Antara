import { ArrowUpRightIcon, CheckIcon, ChevronDownIcon, Clock3Icon, CornerDownRightIcon, HourglassIcon, MinusIcon, SendIcon, UserRoundIcon, XIcon, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { DATE_TIME } from "@/lib/antara";
import { cn } from "@/lib/utils";

export type ChainStep = {
  position: number;
  total: number;
  kind: string;
  approver_id?: string | null;
  approver_group?: string | null;
  approver_name?: string | null;
  reason?: string | null;
  status: string;
  escalation_level?: number;
  escalated_to?: string | null;
  escalated_to_name?: string | null;
  delegated_from?: string | null;
  delegated_from_name?: string | null;
  decided_by?: string | null;
  decided_by_name?: string | null;
  activated_at?: string | null;
  due_at?: string | null;
  decided_at?: string | null;
  note?: string | null;
};

export type ChainEvent = {
  position?: number | null;
  kind: string;
  actor_id?: string | null;
  actor_name?: string | null;
  target?: string | null;
  target_name?: string | null;
  note?: string | null;
  at?: string | null;
};

export type ChainView = { steps: ChainStep[]; events: ChainEvent[] };

const KIND_LABEL: Record<string, string> = { manager: "Manager", owner: "Resource owner", "security-lead": "Security lead" };
const GROUP_LABEL: Record<string, string> = { "security-leads": "Security leads", managers: "Managers" };

type Look = { icon: LucideIcon; dot: string; text: string; word: string };
const LOOKS: Record<string, Look> = {
  APPROVED: { icon: CheckIcon, dot: "bg-signal text-white border-signal", text: "text-signal", word: "Approved" },
  DENIED: { icon: XIcon, dot: "bg-destructive text-white border-destructive", text: "text-destructive", word: "Denied" },
  PENDING: { icon: HourglassIcon, dot: "bg-waiting/10 text-waiting border-waiting ring-4 ring-waiting/10", text: "text-waiting", word: "Waiting" },
  WAITING: { icon: MinusIcon, dot: "bg-card text-faint border-border", text: "text-faint", word: "Not started" },
  EXPIRED: { icon: Clock3Icon, dot: "bg-muted text-muted-foreground border-border", text: "text-muted-foreground", word: "Expired" },
  CANCELLED: { icon: MinusIcon, dot: "bg-muted text-faint border-border", text: "text-faint", word: "Not needed" },
};

const lookOf = (status: string) => LOOKS[status] ?? LOOKS.WAITING;

export function holderName(step: ChainStep): string {
  return step.approver_id ? step.approver_name || step.approver_id : GROUP_LABEL[step.approver_group || ""] || step.approver_group || "Approvers";
}

const when = (iso?: string | null) => (iso ? DATE_TIME.format(new Date(iso)) : "");

export function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  return now;
}

export function clock(seconds: number): string {
  const whole = Math.max(0, Math.round(Math.abs(seconds)));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const rest = whole % 60;
  if (hours) return `${hours}h ${String(minutes).padStart(2, "0")}m`;
  return `${minutes}m ${String(rest).padStart(2, "0")}s`;
}

export function SlaCountdown({ step, className }: { step: ChainStep; className?: string }) {
  const live = step.status === "PENDING" && !!step.due_at;
  const now = useNow(live);
  if (!live) return null;
  const left = (new Date(step.due_at as string).getTime() - now) / 1000;
  const next = (step.escalation_level || 0) === 0 ? "escalates" : "goes to the security leads";
  const late = left < 0;
  const soon = !late && left < 60;
  return (
    <span
      className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums", late ? "border-destructive/25 bg-destructive/[0.06] text-destructive" : soon ? "border-waiting/25 bg-waiting/[0.08] text-waiting" : "border-border bg-muted text-muted-foreground", className)}
      title={`Each step has an SLA; when it runs out the step ${next}.`}
    >
      <Clock3Icon className="size-3" aria-hidden />
      {late ? `${clock(left)} over SLA` : `${next} in ${clock(left)}`}
    </span>
  );
}

export function ApprovalStepper({ chain, className }: { chain: ChainView; className?: string }) {
  return (
    <ol className={cn("flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs", className)} aria-label="Approval steps">
      {chain.steps.map((step, index) => {
        const look = lookOf(step.status);
        return (
          <li key={step.position} className="flex items-center gap-1.5">
            {index > 0 && <span className={cn("h-px w-4", chain.steps[index - 1].status === "APPROVED" ? "bg-signal/60" : "bg-border")} aria-hidden />}
            <span className={cn("flex size-4 items-center justify-center rounded-full border", look.dot)}>
              <look.icon className="size-2.5" aria-hidden />
            </span>
            <span className={cn(step.status === "PENDING" ? "text-foreground font-medium" : "text-muted-foreground")}>
              {step.status === "APPROVED" && step.decided_by ? step.decided_by_name || step.decided_by : holderName(step)}
            </span>
            <span className="sr-only">{look.word}</span>
          </li>
        );
      })}
    </ol>
  );
}

function EventLine({ event }: { event: ChainEvent }) {
  const target = event.target_name || (event.target === "security-leads" ? "the security leads" : event.target);
  if (event.kind === "escalated") {
    return (
      <li className="text-waiting flex gap-1.5 text-xs">
        <ArrowUpRightIcon className="mt-0.5 size-3 shrink-0" aria-hidden />
        <span>
          Escalated to <b className="font-medium">{target}</b>
          {event.note ? <span className="text-muted-foreground"> · {event.note}</span> : null}
          <span className="text-faint"> · {when(event.at)}</span>
        </span>
      </li>
    );
  }
  if (event.kind === "delegated") {
    return (
      <li className="text-muted-foreground flex gap-1.5 text-xs">
        <CornerDownRightIcon className="mt-0.5 size-3 shrink-0" aria-hidden />
        <span>
          {event.actor_name || event.actor_id} is away, so <b className="text-foreground font-medium">{target}</b> decides for them
          <span className="text-faint"> · {when(event.at)}</span>
        </span>
      </li>
    );
  }
  if ((event.kind === "approved" || event.kind === "denied") && event.target) {
    return (
      <li className="text-muted-foreground flex gap-1.5 text-xs">
        <CornerDownRightIcon className="mt-0.5 size-3 shrink-0" aria-hidden />
        <span>Decided on behalf of {target}</span>
      </li>
    );
  }
  return null;
}

export function ApprovalTimeline({ chain, requester, requestedAt, className }: { chain: ChainView; requester?: string | null; requestedAt?: string | null; className?: string }) {
  const requested = chain.events.find((event) => event.kind === "requested");
  const expired = chain.events.find((event) => event.kind === "expired");
  const asked = requester || requested?.actor_name || requested?.actor_id;
  return (
    <ol className={cn("relative grid gap-0", className)} aria-label="Approval timeline">
      <TimelineRow icon={SendIcon} dot="bg-primary/10 text-primary border-primary/30" line>
        <p className="text-sm">
          <span className="font-medium">{asked || "Requested"}</span> {asked ? "asked" : ""}
        </p>
        <p className="text-faint text-xs">{when(requestedAt || requested?.at)}</p>
      </TimelineRow>
      {chain.steps.map((step, index) => {
        const look = lookOf(step.status);
        const events = chain.events.filter((event) => event.position === step.position);
        const decider = step.decided_by_name || step.decided_by;
        return (
          <TimelineRow key={step.position} icon={look.icon} dot={look.dot} line={index < chain.steps.length - 1 || !!expired}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-faint text-[11px] font-medium tracking-[0.08em] uppercase">
                Step {step.position} of {step.total} · {KIND_LABEL[step.kind] ?? step.kind}
              </span>
              <span className={cn("text-xs font-medium", look.text)}>{look.word}</span>
              <SlaCountdown step={step} />
            </div>
            <p className="mt-0.5 flex items-center gap-1.5 text-sm">
              <UserRoundIcon className="text-faint size-3.5" aria-hidden />
              <span className="font-medium">{holderName(step)}</span>
              {step.delegated_from && <span className="text-muted-foreground text-xs">for {step.delegated_from_name || step.delegated_from}</span>}
            </p>
            {step.reason && <p className="text-muted-foreground mt-0.5 text-xs leading-relaxed">Why: {step.reason}</p>}
            {(step.status === "APPROVED" || step.status === "DENIED") && decider && (
              <p className={cn("mt-1 text-xs", look.text)}>
                {look.word} by <b className="font-medium">{decider}</b>
                <span className="text-faint"> · {when(step.decided_at)}</span>
              </p>
            )}
            {step.note && <blockquote className="text-muted-foreground mt-1 border-s-2 ps-2 text-xs">“{step.note}”</blockquote>}
            {step.status === "PENDING" && step.activated_at && <p className="text-faint mt-0.5 text-xs">With them since {when(step.activated_at)}</p>}
            {events.length > 0 && <ul className="mt-1.5 grid gap-1">{events.map((event, at) => <EventLine key={at} event={event} />)}</ul>}
          </TimelineRow>
        );
      })}
      {expired && (
        <TimelineRow icon={Clock3Icon} dot={LOOKS.EXPIRED.dot}>
          <p className="text-sm font-medium">Expired</p>
          <p className="text-faint text-xs">{expired.note} · {when(expired.at)}</p>
        </TimelineRow>
      )}
    </ol>
  );
}

function TimelineRow({ icon: Icon, dot, line = false, children }: { icon: LucideIcon; dot: string; line?: boolean; children: React.ReactNode }) {
  return (
    <li className="relative flex gap-3 pb-4 last:pb-0">
      {line && <span className="bg-border absolute top-6 bottom-0 left-[11px] w-px" aria-hidden />}
      <span className={cn("relative z-[1] flex size-6 shrink-0 items-center justify-center rounded-full border", dot)}>
        <Icon className="size-3" aria-hidden />
      </span>
      <div className="min-w-0 flex-1 pt-0.5">{children}</div>
    </li>
  );
}

export function currentStep(chain: ChainView | null | undefined): ChainStep | undefined {
  return chain?.steps.find((step) => step.status === "PENDING");
}

export function ApprovalHistory({ chain, requester, requestedAt, className }: { chain: ChainView; requester?: string | null; requestedAt?: string | null; className?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className={className}>
      <CollapsibleTrigger className="text-primary hover:text-primary/80 inline-flex items-center gap-1 text-xs font-medium">
        <ChevronDownIcon className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden />
        {open ? "Hide approval history" : "Show approval history"}
      </CollapsibleTrigger>
      <CollapsibleContent className="mt-3 rounded-xl border bg-card/80 px-4 py-3">
        <ApprovalTimeline chain={chain} requester={requester} requestedAt={requestedAt} />
      </CollapsibleContent>
    </Collapsible>
  );
}
