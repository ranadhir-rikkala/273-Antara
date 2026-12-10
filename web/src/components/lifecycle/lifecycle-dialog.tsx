import { CheckCircle2Icon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { DirectoryView, Person } from "@/components/org/model";
import { ErrorText, Hint } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { postJson } from "@/lib/api";
import { lengthHint, MIN_REASON } from "@/lib/hints";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { type Ask, type Kind, KIND_VERB, missing, moment, type Plan, todayUtc, userIdFor } from "./model";
import { PlanView } from "./plan-view";

type Started = { event_id: string; workflow_id: string; plan: Plan };

const FIELD = "grid gap-1.5 text-sm font-medium";
const SELECT =
  "border-input focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 h-8 w-full rounded-lg border bg-transparent px-2 text-sm outline-none focus-visible:ring-3";

function blank(kind: Kind, person: Person | null, viewer: string, admin: boolean): Ask {
  return {
    kind,
    user_id: person?.user_id ?? "",
    display_name: person?.display_name ?? "",
    title: person?.title ?? "",
    department: person?.department ?? "",
    manager_id: person ? (person.manager_id ?? "") : admin ? "" : viewer,
    group: "employees",
    reason: "",
    start_date: kind === "joiner" ? todayUtc() : "",
    end_date: "",
    effective_date: "",
  };
}

function RevokePreview({ plan, names }: { plan: Plan | null; names: Map<string, string> }) {
  if (!plan) return <p className="text-faint text-xs">Checking what they hold…</p>;
  const handover = plan.handover_to ? (names.get(plan.handover_to) ?? plan.handover_name) : plan.handover_name;
  return (
    <section className="grid gap-1.5" aria-label="Access that will be revoked">
      <h3 className="text-destructive text-xs font-semibold tracking-wide uppercase">Will be revoked ({plan.revokes.length})</h3>
      {plan.revokes.length ? (
        <ul className="grid max-h-40 gap-1 overflow-y-auto pe-1">
          {plan.revokes.map((revoke) => (
            <li key={revoke.grant_id} className="bg-card flex items-center justify-between gap-3 rounded-lg border px-3 py-1.5 text-sm">
              <span>
                <span className="capitalize">{revoke.role}</span> on {revoke.system}
              </span>
              {revoke.live && <span className="text-faint text-xs">real system</span>}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted-foreground text-sm">No live grants to revoke.</p>
      )}
      <p className="text-muted-foreground text-xs">
        Sign-in is disabled{plan.cancels ? `, ${plan.cancels} open request${plan.cancels === 1 ? "" : "s"} cancelled` : ""} and their work goes to {handover}.
      </p>
    </section>
  );
}

export function LifecycleDialog({ kind, person, directory, onClose }: { kind: Kind; person: Person | null; directory: DirectoryView; onClose: () => void }) {
  const { identity, refresh } = useSession();
  const admin = !!identity?.groups.some((group) => group === "people-ops" || group === "security-leads");
  const [ask, setAsk] = useState<Ask>(() => blank(kind, person, identity?.user ?? "", admin));
  const [idTouched, setIdTouched] = useState(false);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [started, setStarted] = useState<Started | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const names = useMemo(() => new Map(directory.people.map((item) => [item.user_id, item.display_name])), [directory]);
  const departments = useMemo(() => [...new Set(directory.people.map((item) => item.department).filter(Boolean))].sort(), [directory]);
  const managers = useMemo(
    () =>
      directory.people
        .filter((item) => item.active && item.user_id !== ask.user_id && (kind !== "joiner" || item.groups.includes("managers")))
        .sort((a, b) => a.display_name.localeCompare(b.display_name)),
    [directory, ask.user_id, kind],
  );
  const today = todayUtc();
  const [scheduled, setScheduled] = useState(false);
  const [revokes, setRevokes] = useState<Plan | null>(null);
  useEffect(() => {
    if (kind !== "leaver" || !person) return;
    let live = true;
    postJson<{ plan: Plan }>("/lifecycle/preview", { ...blank("leaver", person, "", true), reason: "" })
      .then((answer) => live && setRevokes(answer.plan))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [kind, person]);
  const subject = ask.display_name || person?.display_name || "the new person";
  const first = subject.split(" ")[0];

  const set = (patch: Partial<Ask>) => {
    setAsk((current) => ({ ...current, ...patch }));
    setPlan(null);
    setProblem(null);
  };

  const call = async (path: string) => {
    setBusy(true);
    setProblem(null);
    try {
      return await postJson<{ plan: Plan } & Partial<Started>>(path, { ...ask, reason: ask.reason.trim() });
    } catch (failure) {
      setProblem((failure as Error).message);
      return null;
    } finally {
      setBusy(false);
    }
  };

  const review = async () => {
    const answer = await call("/lifecycle/preview");
    if (answer) setPlan(answer.plan);
  };

  const confirm = async () => {
    const answer = await call("/lifecycle/events");
    if (answer) {
      setStarted(answer as Started);
      refresh();
    }
  };

  const gap = missing(ask) ?? (kind === "leaver" && scheduled && !ask.effective_date ? "Choose the last day" : null);
  const reasonGap = lengthHint(ask.reason, MIN_REASON);
  const ready = !gap && !reasonGap;
  const title = kind === "joiner" ? "Onboard a new person" : `${KIND_VERB[kind]} ${person?.display_name}`;
  const description = started
    ? "Started. Each step is recorded in the lifecycle timeline as it finishes."
    : plan
      ? "Check exactly what changes. Nothing has happened yet."
      : kind === "joiner"
        ? "They get the birthright access their department and role are entitled to, and a welcome note."
        : kind === "mover"
          ? "New birthrights are granted now; access only the old role justified is removed after a short overlap."
          : "Sign-in is disabled, every grant is revoked on the real systems, and their work goes to their manager.";

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>

        {started ? (
          <div className="grid gap-3">
            <p className="flex items-start gap-2 text-sm leading-relaxed">
              <CheckCircle2Icon className="text-signal mt-0.5 size-4 shrink-0" />
              {kind === "joiner"
                ? `${first} is in the directory. Birthright access is being granted now.`
                : kind === "mover"
                  ? `${first}'s move is under way.`
                  : started.plan.effective_at
                    ? `${first}'s offboarding is scheduled for ${moment(started.plan.effective_at)}. Nothing changes until then.`
                    : `${first} is being offboarded. You get a report when every grant is removed.`}
            </p>
            <p className="text-faint font-mono text-xs">{started.workflow_id}</p>
          </div>
        ) : plan ? (
          <PlanView plan={plan} names={names} />
        ) : (
          <div className="grid gap-3.5">
            {kind === "joiner" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <label className={FIELD}>
                    Full name
                    <Input
                      value={ask.display_name}
                      maxLength={80}
                      onChange={(event) => set({ display_name: event.target.value, ...(idTouched ? {} : { user_id: userIdFor(event.target.value) }) })}
                      placeholder="Priya Shah"
                    />
                  </label>
                  <label className={FIELD}>
                    User id
                    <Input
                      value={ask.user_id}
                      maxLength={32}
                      onChange={(event) => {
                        setIdTouched(true);
                        set({ user_id: event.target.value.toLowerCase() });
                      }}
                      placeholder="priya.shah"
                      className="font-mono"
                    />
                  </label>
                </div>
                <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Starts as">
                  {(
                    [
                      ["employees", "Employee", "Full-time staff"],
                      ["contractors", "Contractor", "Time-limited, narrower access"],
                    ] as const
                  ).map(([group, label, hint]) => (
                    <button
                      key={group}
                      type="button"
                      role="radio"
                      aria-checked={ask.group === group}
                      onClick={() => set({ group, end_date: group === "contractors" ? ask.end_date : "" })}
                      className={cn("rounded-xl border px-3 py-2 text-start transition-colors", ask.group === group ? "border-primary/50 bg-accent ring-primary/15 ring-2" : "hover:bg-accent/50")}
                    >
                      <div className="text-sm font-medium">{label}</div>
                      <div className="text-muted-foreground text-xs">{hint}</div>
                    </button>
                  ))}
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <label className={FIELD}>
                    Start date
                    <Input type="date" value={ask.start_date} min={today} onChange={(event) => set({ start_date: event.target.value })} />
                    <span className="text-muted-foreground text-xs font-normal">Access is granted that morning (UTC).</span>
                  </label>
                  {ask.group === "contractors" && (
                    <label className={FIELD}>
                      End date
                      <Input type="date" value={ask.end_date} min={ask.start_date || today} required onChange={(event) => set({ end_date: event.target.value })} />
                      <span className="text-muted-foreground text-xs font-normal">Offboarded automatically at the end of that day.</span>
                    </label>
                  )}
                </div>
              </>
            )}
            {kind === "leaver" && (
              <>
                <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="When access ends">
                  {(
                    [
                      [false, "Now", "Sign-in and access end at once"],
                      [true, "On a date", "At the end of their last day (UTC)"],
                    ] as const
                  ).map(([later, label, hint]) => (
                    <button
                      key={label}
                      type="button"
                      role="radio"
                      aria-checked={scheduled === later}
                      onClick={() => {
                        setScheduled(later);
                        set({ effective_date: later ? ask.effective_date || today : "" });
                      }}
                      className={cn("rounded-xl border px-3 py-2 text-start transition-colors", scheduled === later ? "border-primary/50 bg-accent ring-primary/15 ring-2" : "hover:bg-accent/50")}
                    >
                      <div className="text-sm font-medium">{label}</div>
                      <div className="text-muted-foreground text-xs">{hint}</div>
                    </button>
                  ))}
                </div>
                {scheduled && (
                  <label className={FIELD}>
                    Last day
                    <Input type="date" value={ask.effective_date} min={today} onChange={(event) => set({ effective_date: event.target.value })} />
                  </label>
                )}
                <RevokePreview plan={revokes} names={names} />
              </>
            )}
            {kind !== "leaver" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <label className={FIELD}>
                    Department
                    <select className={SELECT} value={ask.department} onChange={(event) => set({ department: event.target.value })}>
                      {kind === "joiner" && (
                        <option value="" disabled>
                          Choose a department
                        </option>
                      )}
                      {departments.map((department) => (
                        <option key={department} value={department}>
                          {department}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className={FIELD}>
                    Title
                    <Input value={ask.title} maxLength={80} onChange={(event) => set({ title: event.target.value })} placeholder="Analyst" />
                  </label>
                </div>
                <label className={FIELD}>
                  Manager
                  <select className={SELECT} value={ask.manager_id} onChange={(event) => set({ manager_id: event.target.value })} disabled={kind === "joiner" && !admin}>
                    {kind === "joiner" ? (
                      <option value="" disabled>
                        Choose a manager
                      </option>
                    ) : (
                      <option value="">No manager</option>
                    )}
                    {managers.map((item) => (
                      <option key={item.user_id} value={item.user_id}>
                        {item.display_name}
                        {item.title ? `, ${item.title}` : ""}
                      </option>
                    ))}
                  </select>
                </label>
              </>
            )}
            <label className={FIELD}>
              Reason
              <Textarea
                value={ask.reason}
                maxLength={1000}
                rows={3}
                onChange={(event) => set({ reason: event.target.value })}
                aria-describedby="lifecycle-reason-hint"
                placeholder={kind === "joiner" ? "Hired as a finance analyst" : kind === "mover" ? "Transferring to the analytics team" : "Resigned to join another company"}
              />
              <span id="lifecycle-reason-hint" className="text-muted-foreground text-xs font-normal">
                Written to the audit log.{reasonGap && ` ${reasonGap}.`}
              </span>
            </label>
          </div>
        )}

        <ErrorText>{problem}</ErrorText>
        {!plan && !started && <Hint>{gap}</Hint>}
        <DialogFooter>
          {started ? (
            <Button className="rounded-full" onClick={onClose}>
              Done
            </Button>
          ) : plan ? (
            <>
              <Button variant="ghost" className="rounded-full" onClick={() => setPlan(null)} disabled={busy}>
                Back
              </Button>
              <Button className="rounded-full" variant={kind === "leaver" ? "destructive" : "default"} onClick={confirm} disabled={busy}>
                {kind === "joiner" ? `Onboard ${first}` : `${KIND_VERB[kind]} ${first}`}
              </Button>
            </>
          ) : (
            <>
              <Button variant="ghost" className="rounded-full" onClick={onClose}>
                Cancel
              </Button>
              <Button className="rounded-full" disabled={busy || !ready} onClick={review}>
                Review changes
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

type PersonDialogProps = { person: Person; directory: DirectoryView; onClose: () => void };

export function MoveDialog(props: PersonDialogProps) {
  return <LifecycleDialog kind="mover" {...props} />;
}

export function OffboardDialog(props: PersonDialogProps) {
  return <LifecycleDialog kind="leaver" {...props} />;
}
