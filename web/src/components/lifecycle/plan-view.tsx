import { ArrowRightLeftIcon, BanIcon, CalendarClockIcon, CircleMinusIcon, CirclePlusIcon, ClockIcon, InfoIcon, LockIcon, ShieldCheckIcon, UserRoundCheckIcon } from "lucide-react";
import type { ComponentType, ReactNode } from "react";
import { StatusBadge, type Tone } from "@/components/page";
import { cn } from "@/lib/utils";
import { duration, moment, type Plan } from "./model";

const RISK_TONE: Record<string, Tone> = { low: "good", medium: "warn", high: "bad" };

function Group({ icon: Icon, title, tone, children }: { icon: ComponentType<{ className?: string }>; title: string; tone: "add" | "remove" | "keep" | "note"; children: ReactNode }) {
  return (
    <section className="grid gap-1.5">
      <h3
        className={cn(
          "flex items-center gap-1.5 text-xs font-semibold tracking-wide uppercase",
          tone === "add" && "text-signal",
          tone === "remove" && "text-destructive",
          tone === "keep" && "text-muted-foreground",
          tone === "note" && "text-primary",
        )}
      >
        <Icon className="size-3.5" />
        {title}
      </h3>
      <ul className="grid gap-1">{children}</ul>
    </section>
  );
}

function Row({ label, hint, badge }: { label: ReactNode; hint?: ReactNode; badge?: ReactNode }) {
  return (
    <li className="bg-card flex items-start gap-3 rounded-lg border px-3 py-2">
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium">{label}</span>
        {hint && <span className="text-muted-foreground block text-xs leading-relaxed">{hint}</span>}
      </span>
      {badge}
    </li>
  );
}

const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? "" : "s"}`;

export function PlanView({ plan, names }: { plan: Plan; names: Map<string, string> }) {
  const first = plan.display_name.split(" ")[0];
  const handover = plan.handover_to ? (names.get(plan.handover_to) ?? plan.handover_name) : plan.handover_name;
  const handed = plan.owed + plan.owned.length + plan.reports.length;
  const nothing = !plan.grants.length && !plan.revokes.length && !plan.keeps.length && !plan.cancels && !plan.reroutes && !handed && !plan.disable;

  return (
    <div className="grid max-h-[52vh] gap-4 overflow-y-auto pe-1">
      {(plan.effective_at || plan.ends_at) && (
        <Group icon={CalendarClockIcon} title="When" tone="note">
          {plan.effective_at && (
            <Row
              label={plan.kind === "joiner" ? `Access starts ${moment(plan.effective_at)}` : `Runs ${moment(plan.effective_at)}`}
              hint="A durable timer holds the steps below until then; it survives restarts. Nothing changes before it fires."
            />
          )}
          {plan.ends_at && <Row label={`Contract ends ${moment(plan.ends_at)}`} hint={`${first} is offboarded automatically at that moment.`} />}
        </Group>
      )}
      {plan.disable && (
        <Group icon={LockIcon} title="Account" tone="remove">
          <Row label={`${first}'s sign-in is disabled first`} hint="Before anything else runs, so no new session can start." />
        </Group>
      )}
      {plan.grants.length > 0 && (
        <Group icon={CirclePlusIcon} title={`Granted (${plan.grants.length})`} tone="add">
          {plan.grants.map((grant) => (
            <Row
              key={`${grant.resource_id}-${grant.role}`}
              label={
                <>
                  <span className="capitalize">{grant.role}</span> on {grant.name}
                </>
              }
              hint={`${grant.why}${grant.live ? "" : " Recorded only: this system has no live connector."}`}
              badge={grant.risk && <StatusBadge tone={RISK_TONE[grant.risk] ?? ""}>{grant.risk}</StatusBadge>}
            />
          ))}
        </Group>
      )}
      {plan.revokes.length > 0 && (
        <Group icon={CircleMinusIcon} title={`Removed (${plan.revokes.length})`} tone="remove">
          {plan.overlap_seconds > 0 && (
            <li className="text-muted-foreground flex items-center gap-1.5 text-xs">
              <ClockIcon className="size-3.5" />
              Kept for {duration(plan.overlap_seconds)} after the move so work can be handed over, then removed.
            </li>
          )}
          {plan.revokes.map((revoke) => (
            <Row
              key={revoke.grant_id}
              label={
                <>
                  <span className="capitalize">{revoke.role}</span> on {revoke.system}
                </>
              }
              hint={`${revoke.why}${revoke.live ? " Removed on the real system." : ""}`}
            />
          ))}
        </Group>
      )}
      {plan.keeps.length > 0 && (
        <Group icon={ShieldCheckIcon} title={`Kept (${plan.keeps.length})`} tone="keep">
          {plan.keeps.map((keep) => (
            <Row
              key={keep.grant_id}
              label={
                <>
                  <span className="capitalize">{keep.role}</span> on {keep.system}
                </>
              }
              hint={keep.why}
            />
          ))}
        </Group>
      )}
      {(plan.cancels > 0 || plan.reroutes > 0) && (
        <Group icon={ArrowRightLeftIcon} title="Requests" tone="note">
          {plan.cancels > 0 && <Row label={`${plural(plan.cancels, "pending request")} cancelled`} hint={`${first} no longer needs them.`} />}
          {plan.reroutes > 0 && <Row label={`${plural(plan.reroutes, "open request")} sent to the new manager`} hint="The old manager no longer decides them." />}
        </Group>
      )}
      {handed > 0 && (
        <Group icon={UserRoundCheckIcon} title={`Handed over to ${handover}`} tone="note">
          {plan.owed > 0 && <Row label={`${plural(plan.owed, "approval")} ${first} was due to decide`} />}
          {plan.owned.length > 0 && <Row label={`Owner of ${plural(plan.owned.length, "resource")}`} hint={plan.owned.join(", ")} />}
          {plan.reports.length > 0 && <Row label={`${plural(plan.reports.length, "direct report")}`} hint={plan.reports.map((id) => names.get(id) ?? id).join(", ")} />}
        </Group>
      )}
      {plan.notes.length > 0 && (
        <Group icon={InfoIcon} title="Notes" tone="keep">
          {plan.notes.map((note) => (
            <Row key={note} label={note} />
          ))}
        </Group>
      )}
      {nothing && (
        <p className="text-muted-foreground flex items-center gap-2 text-sm">
          <BanIcon className="size-4" />
          No access changes: only the directory record is updated.
        </p>
      )}
    </div>
  );
}
