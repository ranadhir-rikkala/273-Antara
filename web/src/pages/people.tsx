import { BadgeCheckIcon, Building2Icon, CheckIcon, ClockIcon, CrownIcon, NetworkIcon, ShieldCheckIcon, UserCogIcon, UsersIcon, XIcon } from "lucide-react";
import { useMemo, useState, type ComponentType, type ReactNode } from "react";
import { Empty, ErrorText, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { api, postJson } from "@/lib/api";
import { ROLE_NAMES, roleOf, waitedFor } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type Person = {
  user_id: string;
  display_name: string;
  title: string;
  department: string;
  manager_id: string | null;
  groups: string[];
  source: string;
  active: boolean;
  can_change: boolean;
};

export type RoleChange = {
  change_id: string;
  user_id: string;
  add: string[];
  remove: string[];
  reason: string;
  requested_by: string;
  status: "PENDING" | "APPROVED" | "REJECTED";
  decided_by: string | null;
  created_at: string | null;
  decided_at: string | null;
  can_decide: boolean;
};

export type DirectoryView = { people: Person[]; changes: RoleChange[]; roles: string[] };

const PRIVILEGED = new Set(["security-leads", "operators"]);
const STATUS_TONE: Record<RoleChange["status"], Tone> = { PENDING: "warn", APPROVED: "good", REJECTED: "bad" };

export function useDirectory() {
  return usePolled(() => api<DirectoryView>("/directory"));
}

export function PeoplePage() {
  const { identity } = useSession();
  const { data, error } = useDirectory();
  const [editing, setEditing] = useState<Person | null>(null);
  const people = useMemo(() => data?.people ?? [], [data]);
  const names = useMemo(() => new Map(people.map((person) => [person.user_id, person.display_name])), [people]);
  const pending = (data?.changes ?? []).filter((change) => change.status === "PENDING");
  const history = (data?.changes ?? []).filter((change) => change.status !== "PENDING");
  const managers = people.filter((person) => person.groups.includes("managers")).length;
  const privileged = people.filter((person) => person.groups.some((group) => PRIVILEGED.has(group))).length;

  return (
    <Page className="max-w-6xl">
      <PageHeader title="People & roles">
        <StatusBadge tone="good">Built-in directory</StatusBadge>
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        Every request is checked against this directory, so a role change takes effect within seconds of its approval. A manager or a security lead
        asks for the change, and a different security lead approves it. Both steps are written to the audit log.
      </p>
      <ErrorText>{error}</ErrorText>

      <div className="mb-8 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi icon={UsersIcon} label="People" value={people.length} />
        <Kpi icon={CrownIcon} label="Managers" value={managers} />
        <Kpi icon={ShieldCheckIcon} label="Privileged" value={privileged} hint="security leads and SREs" />
        <Kpi icon={ClockIcon} label="Waiting for approval" value={pending.length} tone={pending.length ? "warn" : ""} />
      </div>

      {pending.length > 0 && (
        <Section title="Waiting for a decision" icon={ClockIcon}>
          <div className="grid gap-3">
            {pending.map((change) => (
              <PendingChange key={change.change_id} change={change} names={names} self={identity?.user ?? ""} />
            ))}
          </div>
        </Section>
      )}

      <Section title="Directory" icon={UsersIcon}>
        {data && !people.length ? (
          <Empty title="No one is in the directory yet" />
        ) : (
          <div className="bg-card/60 overflow-x-auto rounded-2xl border">
            <table className="w-full min-w-[760px] text-sm">
              <thead className="text-faint border-b text-xs">
                <tr>
                  <th className="px-4 py-2.5 text-start font-normal">Person</th>
                  <th className="px-4 py-2.5 text-start font-normal">Department</th>
                  <th className="px-4 py-2.5 text-start font-normal">Reports to</th>
                  <th className="px-4 py-2.5 text-start font-normal">Roles</th>
                  <th className="px-4 py-2.5 text-start font-normal">Source</th>
                  <th className="px-4 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {people.map((person) => (
                  <tr key={person.user_id} className={cn(person.user_id === identity?.user && "bg-accent/40")}>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3">
                        <Initial name={person.display_name} />
                        <div className="min-w-0">
                          <div className="font-medium">
                            {person.display_name}
                            {person.user_id === identity?.user && <span className="text-faint ms-1.5 text-xs font-normal">you</span>}
                          </div>
                          <div className="text-faint truncate text-xs">{person.title} · {person.user_id}</div>
                        </div>
                      </div>
                    </td>
                    <td className="text-muted-foreground px-4 py-3">{person.department || "—"}</td>
                    <td className="text-muted-foreground px-4 py-3">{person.manager_id ? names.get(person.manager_id) ?? person.manager_id : "—"}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {person.groups.map((group) => (
                          <RoleChip key={group} group={group} />
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <span className="text-faint inline-flex items-center gap-1 text-xs">
                        <Building2Icon className="size-3.5" />
                        {person.source === "ad" ? "Active Directory" : "Built-in"}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-end">
                      {person.can_change && (
                        <Button size="sm" variant="outline" className="rounded-full" onClick={() => setEditing(person)}>
                          <UserCogIcon /> Change roles
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <div className="grid gap-8 lg:grid-cols-2">
        <Section title="Reporting lines" icon={NetworkIcon}>
          <OrgChart people={people} />
        </Section>
        <Section title="Recent decisions" icon={BadgeCheckIcon}>
          {history.length ? (
            <ol className="bg-card/60 divide-y rounded-2xl border">
              {history.map((change) => (
                <li key={change.change_id} className="flex items-start gap-3 px-4 py-3 text-sm">
                  <span className={cn("mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full", change.status === "APPROVED" ? "bg-signal/15 text-signal" : "bg-destructive/15 text-destructive")}>
                    {change.status === "APPROVED" ? <CheckIcon className="size-3.5" /> : <XIcon className="size-3.5" />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div>
                      <b className="font-medium">{names.get(change.user_id) ?? change.user_id}</b>: {describe(change)}
                    </div>
                    <div className="text-faint text-xs">
                      asked by {names.get(change.requested_by) ?? change.requested_by} · {change.status.toLowerCase()} by {names.get(change.decided_by ?? "") ?? change.decided_by}
                      {change.decided_at && <> · {waitedFor(change.decided_at)} ago</>}
                    </div>
                  </div>
                  <StatusBadge tone={STATUS_TONE[change.status]}>{change.status.toLowerCase()}</StatusBadge>
                </li>
              ))}
            </ol>
          ) : (
            <Empty title="No decisions yet">Approved and rejected role changes appear here.</Empty>
          )}
        </Section>
      </div>

      {editing && data && <ChangeRolesDialog person={editing} roles={data.roles} onClose={() => setEditing(null)} />}
    </Page>
  );
}

function describe(change: Pick<RoleChange, "add" | "remove">) {
  const parts = [
    ...change.add.map((group) => `make ${ROLE_NAMES[group] ?? group}`),
    ...change.remove.map((group) => `remove ${ROLE_NAMES[group] ?? group}`),
  ];
  return parts.join(", ");
}

function Section({ title, icon: Icon, children }: { title: string; icon: ComponentType<{ className?: string }>; children: ReactNode }) {
  return (
    <section className="mb-8">
      <h2 className="text-muted-foreground mb-3 flex items-center gap-2 text-sm font-medium">
        <Icon className="size-4" />
        {title}
      </h2>
      {children}
    </section>
  );
}

function Kpi({ icon: Icon, label, value, hint, tone = "" }: { icon: ComponentType<{ className?: string }>; label: string; value: number; hint?: string; tone?: Tone }) {
  return (
    <div className="bg-card/60 rounded-2xl border px-4 py-3.5">
      <div className="text-faint flex items-center gap-1.5 text-xs">
        <Icon className="size-3.5" />
        {label}
      </div>
      <div className={cn("mt-1 text-2xl font-semibold tabular-nums", tone === "warn" && "text-waiting")}>{value}</div>
      {hint && <div className="text-faint text-xs">{hint}</div>}
    </div>
  );
}

function Initial({ name }: { name: string }) {
  return (
    <span className="bg-accent text-foreground flex size-8 shrink-0 items-center justify-center rounded-full text-sm font-medium uppercase" aria-hidden>
      {name.slice(0, 1)}
    </span>
  );
}

function RoleChip({ group }: { group: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-6 items-center gap-1 rounded-full border px-2 text-xs",
        PRIVILEGED.has(group) ? "border-waiting/40 text-waiting" : group === "managers" ? "border-signal/40 text-signal" : "text-muted-foreground",
      )}
    >
      {PRIVILEGED.has(group) && <ShieldCheckIcon className="size-3" />}
      {group === "managers" && <CrownIcon className="size-3" />}
      {ROLE_NAMES[group] ?? group}
    </span>
  );
}

function PendingChange({ change, names, self }: { change: RoleChange; names: Map<string, string>; self: string }) {
  const { refresh } = useSession();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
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
  const who = names.get(change.user_id) ?? change.user_id;
  const waitingOn =
    change.requested_by === self ? "You asked for this; a different security lead decides it." : change.user_id === self ? "This is your own role; a security lead decides it." : "Waiting on a security lead.";
  return (
    <article className="inbox-item bg-card/60 rounded-2xl border">
      <div className="flex gap-4 px-5 pt-5">
        <span className="bg-accent flex size-9 shrink-0 items-center justify-center rounded-full">
          <UserCogIcon className="size-4" />
        </span>
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 className="font-semibold">
              {who}: {describe(change)}
            </h3>
            <StatusBadge tone="warn">needs a security lead</StatusBadge>
          </div>
          <blockquote className="text-muted-foreground border-s-2 ps-3 text-sm leading-relaxed">{change.reason}</blockquote>
          <p className="text-faint text-xs">
            Asked by {names.get(change.requested_by) ?? change.requested_by}
            {change.created_at && <> · waiting {waitedFor(change.created_at)}</>}
          </p>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2 border-t px-5 py-3">
        {change.can_decide ? (
          <>
            <span className="text-faint me-auto text-xs">Approving changes what {who} can do on the next request.</span>
            <Button variant="ghost" className="text-destructive hover:text-destructive rounded-full" disabled={busy} onClick={() => decide(false)}>
              Reject
            </Button>
            <Button className="rounded-full" disabled={busy} onClick={() => decide(true)}>
              Approve
            </Button>
          </>
        ) : (
          <span className="text-faint text-xs">{waitingOn}</span>
        )}
        {problem && <ErrorText>{problem}</ErrorText>}
      </div>
    </article>
  );
}

function ChangeRolesDialog({ person, roles, onClose }: { person: Person; roles: string[]; onClose: () => void }) {
  const { refresh } = useSession();
  const [chosen, setChosen] = useState(() => new Set(person.groups));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const add = roles.filter((role) => chosen.has(role) && !person.groups.includes(role));
  const remove = roles.filter((role) => !chosen.has(role) && person.groups.includes(role));
  const toggle = (role: string, on: boolean) =>
    setChosen((current) => {
      const next = new Set(current);
      if (on) next.add(role);
      else next.delete(role);
      return next;
    });
  const submit = async () => {
    setBusy(true);
    setProblem(null);
    try {
      await postJson(`/directory/users/${person.user_id}/role-changes`, { add, remove, reason });
      refresh();
      onClose();
    } catch (failure) {
      setProblem((failure as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Change {person.display_name}'s roles</DialogTitle>
          <DialogDescription>
            Now {roleOf(person.groups)}. The change waits for a security lead who did not ask for it, then applies on {person.display_name}'s next request.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-2">
          {roles.map((role) => (
            <label key={role} className="hover:bg-accent/50 flex cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 text-sm">
              <Checkbox checked={chosen.has(role)} onCheckedChange={(value) => toggle(role, value === true)} />
              <span className="flex-1">{ROLE_NAMES[role] ?? role}</span>
              {add.includes(role) && <StatusBadge tone="good">add</StatusBadge>}
              {remove.includes(role) && <StatusBadge tone="bad">remove</StatusBadge>}
              {PRIVILEGED.has(role) && <ShieldCheckIcon className="text-waiting size-4" aria-label="privileged" />}
            </label>
          ))}
        </div>
        <Textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={1000} placeholder="Why? This goes in the audit log." aria-label="Reason" />
        <ErrorText>{problem}</ErrorText>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={busy || (!add.length && !remove.length) || reason.trim().length < 10} onClick={submit}>
            Ask for approval
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function OrgChart({ people }: { people: Person[] }) {
  const reports = new Map<string | null, Person[]>();
  for (const person of people) {
    const key = person.manager_id && people.some((other) => other.user_id === person.manager_id) ? person.manager_id : null;
    reports.set(key, [...(reports.get(key) ?? []), person]);
  }
  const branch = (manager: string | null, depth: number): ReactNode =>
    (reports.get(manager) ?? []).map((person) => (
      <li key={person.user_id}>
        <div className="flex items-center gap-2.5 py-1.5" style={{ paddingInlineStart: depth * 22 }}>
          {depth > 0 && <span className="text-faint" aria-hidden>└</span>}
          <Initial name={person.display_name} />
          <span className="text-sm font-medium">{person.display_name}</span>
          <span className="text-faint truncate text-xs">{person.title}</span>
        </div>
        <ul>{branch(person.user_id, depth + 1)}</ul>
      </li>
    ));
  return (
    <div className="bg-card/60 rounded-2xl border px-4 py-3">
      <ul>{branch(null, 0)}</ul>
    </div>
  );
}
