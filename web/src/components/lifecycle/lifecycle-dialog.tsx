import { CheckCircle2Icon } from "lucide-react";
import { useMemo, useState } from "react";
import type { DirectoryView, Person } from "@/components/org/model";
import { ErrorText } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { postJson } from "@/lib/api";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { type Ask, type Kind, KIND_VERB, type Plan, userIdFor } from "./model";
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
  };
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
    () => directory.people.filter((item) => item.active && item.user_id !== ask.user_id).sort((a, b) => a.display_name.localeCompare(b.display_name)),
    [directory, ask.user_id],
  );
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

  const ready = ask.reason.trim().length >= 10 && (kind !== "joiner" || (ask.display_name.trim() && ask.user_id.trim() && ask.department.trim()));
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
                      onClick={() => set({ group })}
                      className={cn("rounded-xl border px-3 py-2 text-start transition-colors", ask.group === group ? "border-primary/50 bg-accent ring-primary/15 ring-2" : "hover:bg-accent/50")}
                    >
                      <div className="text-sm font-medium">{label}</div>
                      <div className="text-muted-foreground text-xs">{hint}</div>
                    </button>
                  ))}
                </div>
              </>
            )}
            {kind !== "leaver" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <label className={FIELD}>
                    Department
                    <Input value={ask.department} maxLength={60} list="lifecycle-departments" onChange={(event) => set({ department: event.target.value })} placeholder="Finance" />
                    <datalist id="lifecycle-departments">
                      {departments.map((department) => (
                        <option key={department} value={department} />
                      ))}
                    </datalist>
                  </label>
                  <label className={FIELD}>
                    Title
                    <Input value={ask.title} maxLength={80} onChange={(event) => set({ title: event.target.value })} placeholder="Analyst" />
                  </label>
                </div>
                <label className={FIELD}>
                  Manager
                  <select className={SELECT} value={ask.manager_id} onChange={(event) => set({ manager_id: event.target.value })} disabled={kind === "joiner" && !admin}>
                    <option value="">No manager</option>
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
                placeholder={kind === "joiner" ? "Starts Monday on the finance team" : kind === "mover" ? "Transferring to the analytics team" : "Last day is Friday"}
              />
              <span className="text-muted-foreground text-xs font-normal">Written to the audit log.</span>
            </label>
          </div>
        )}

        <ErrorText>{problem}</ErrorText>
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
