import { BadgeCheckIcon, Building2Icon, CheckIcon, ClockIcon, CrownIcon, KeyRoundIcon, NetworkIcon, SendIcon, ShieldCheckIcon, UserCogIcon, UsersIcon, XIcon } from "lucide-react";
import { useCallback, useMemo, useState, type ComponentType, type ReactNode } from "react";
import { Empty, ErrorText, Hint, Metric, MetricStrip, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { canAskFor, canSeeAccess, isSelf, type ActionContext, type PeopleExtension, type PersonAction, type ProfileTab } from "@/components/org/actions";
import { buildOrg, type DirectoryView, type Person, type RoleChange } from "@/components/org/model";
import { LIFECYCLE } from "@/components/lifecycle/extension";
import { OrgChart } from "@/components/org/org-chart";
import { Avatar, DepartmentChip } from "@/components/org/person-bits";
import { PersonPanel } from "@/components/org/person-panel";
import { RequestForDialog } from "@/components/org/request-for-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { api, postJson } from "@/lib/api";
import { lengthHint, MIN_REASON, roleChangeGap } from "@/lib/hints";
import { ROLE_NAMES, roleOf, waitedFor } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type { DirectoryView, Person, RoleChange };

const EXTENSIONS: PeopleExtension[] = [LIFECYCLE];

const PRIVILEGED = new Set(["security-leads", "operators"]);
const STATUS_TONE: Record<RoleChange["status"], Tone> = { PENDING: "warn", APPROVED: "good", REJECTED: "bad" };
const EMPTY: DirectoryView = { people: [], changes: [], roles: [] };
const firstName = (person: Person) => person.display_name.split(" ")[0];

const BUILT_IN: PersonAction[] = [
  { key: "view-access", label: "View access", icon: KeyRoundIcon, when: canSeeAccess, run: (person, context) => context.openProfile(person.user_id, "access") },
  {
    key: "request-mine",
    label: "Request access for myself",
    icon: SendIcon,
    when: (person, context) => isSelf(person, context) && canAskFor(person, context),
    run: () => {
      location.hash = "catalog";
    },
  },
  {
    key: "request-for",
    label: (person) => `Request access for ${firstName(person)}`,
    icon: SendIcon,
    when: (person, context) => !isSelf(person, context) && canAskFor(person, context),
    dialog: RequestForDialog,
  },
  { key: "change-roles", label: "Change roles", icon: UserCogIcon, when: (person) => person.can_change, dialog: ChangeRolesDialog },
  {
    key: "show-team",
    label: (person) => `Show only ${firstName(person)}'s team`,
    icon: NetworkIcon,
    when: (person, context) => context.org.children.has(person.user_id),
    run: (person, context) => context.showTeam(person.user_id),
  },
];

export function useDirectory() {
  return usePolled(() => api<DirectoryView>("/directory"));
}

export function PeoplePage() {
  const { identity } = useSession();
  const { data, error } = useDirectory();
  const directory = data ?? EMPTY;
  const people = directory.people;
  const org = useMemo(() => buildOrg(people), [people]);
  const names = useMemo(() => new Map(people.map((person) => [person.user_id, person.display_name])), [people]);
  const [teamRoot, setTeamRoot] = useState<string | null>(null);
  const [reveal, setReveal] = useState<{ id: string; at: number } | null>(null);
  const [profile, setProfile] = useState<{ id: string; tab: ProfileTab } | null>(null);
  const [running, setRunning] = useState<{ action: PersonAction; person: Person } | null>(null);
  const pending = directory.changes.filter((change) => change.status === "PENDING");
  const history = directory.changes.filter((change) => change.status !== "PENDING");
  const managers = people.filter((person) => person.groups.includes("managers")).length;
  const privileged = people.filter((person) => person.groups.some((group) => PRIVILEGED.has(group))).length;
  const departments = new Set(people.map((person) => person.department).filter(Boolean)).size;

  const openProfile = useCallback((id: string, tab: ProfileTab = "overview") => setProfile({ id, tab }), []);
  const showTeam = useCallback((id: string) => {
    setProfile(null);
    setTeamRoot(id);
  }, []);
  const context = useMemo<ActionContext>(() => ({ viewer: identity, org, directory, openProfile, showTeam }), [identity, org, directory, openProfile, showTeam]);
  const actions = useMemo(() => [...BUILT_IN, ...EXTENSIONS.flatMap((extension) => extension.actions ?? [])], []);
  const runAction = (action: PersonAction, person: Person) => {
    if (action.dialog) {
      setProfile(null);
      setRunning({ action, person });
    } else action.run?.(person, context);
  };
  const changeRoles = actions.find((action) => action.key === "change-roles")!;
  const Running = running?.action.dialog;

  return (
    <Page className="max-w-6xl">
      <PageHeader eyebrow="Company" title="People & roles">
        {EXTENSIONS.map((extension) => extension.toolbar && <extension.toolbar key={extension.key} directory={directory} />)}
        <StatusBadge tone="good">Built-in directory</StatusBadge>
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        Every request is checked against this directory, so a role change takes effect within seconds of its approval. A manager or a security lead
        asks for the change, and a different security lead approves it. Both steps are written to the audit log.
      </p>
      <ErrorText>{error}</ErrorText>

      <MetricStrip>
        <Metric icon={UsersIcon} label="People" value={people.length} hint={`across ${departments} departments`} />
        <Metric icon={CrownIcon} label="Managers" value={managers} hint="approve their reports" />
        <Metric icon={ShieldCheckIcon} label="Privileged" value={privileged} hint="security leads and SREs" />
        <Metric icon={ClockIcon} label="Waiting for approval" value={pending.length} hint="role changes" tone={pending.length ? "warn" : ""} />
      </MetricStrip>

      {pending.length > 0 && (
        <Section title="Waiting for a decision" icon={ClockIcon}>
          <div className="grid gap-3">
            {pending.map((change) => (
              <PendingChange key={change.change_id} change={change} names={names} self={identity?.user ?? ""} />
            ))}
          </div>
        </Section>
      )}

      <Section title="Org chart" icon={NetworkIcon}>
        {data && !people.length ? (
          <Empty title="No one is in the directory yet" />
        ) : (
          <OrgChart
            org={org}
            context={context}
            actions={actions}
            teamRoot={teamRoot}
            onTeamRoot={setTeamRoot}
            reveal={reveal}
            onOpen={openProfile}
            onAction={runAction}
          />
        )}
      </Section>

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
                      <button type="button" className="group flex items-center gap-3 text-start" onClick={() => openProfile(person.user_id)}>
                        <Avatar name={person.display_name} department={person.department} size="sm" />
                        <span className="min-w-0">
                          <span className="block font-medium group-hover:underline">
                            {person.display_name}
                            {person.user_id === identity?.user && <span className="text-faint ms-1.5 text-xs font-normal">you</span>}
                          </span>
                          <span className="text-faint block truncate text-xs">
                            {person.title} · {person.user_id}
                          </span>
                        </span>
                      </button>
                    </td>
                    <td className="px-4 py-3">{person.department ? <DepartmentChip department={person.department} /> : <span className="text-muted-foreground">—</span>}</td>
                    <td className="text-muted-foreground px-4 py-3">{person.manager_id ? names.get(person.manager_id) ?? person.manager_id : "—"}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {person.groups.map((group) => (
                          <RoleChip key={group} group={group} />
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <span className="text-faint inline-flex items-center gap-1 text-xs whitespace-nowrap">
                        <Building2Icon className="size-3.5" />
                        {person.source === "ad" ? "Active Directory" : "Built-in"}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-end">
                      {changeRoles.when(person, context) && (
                        <Button size="sm" variant="outline" className="rounded-full" onClick={() => runAction(changeRoles, person)}>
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

      <PersonPanel
        id={profile?.id ?? null}
        tab={profile?.tab ?? "overview"}
        onTab={(tab) => setProfile((current) => current && { ...current, tab })}
        context={context}
        actions={actions}
        onAction={runAction}
        onSelect={(id) => setProfile({ id, tab: "overview" })}
        onLocate={(id) => {
          setProfile(null);
          setReveal({ id, at: Date.now() });
        }}
        onClose={() => setProfile(null)}
      />
      {running && Running && data && <Running person={running.person} directory={directory} onClose={() => setRunning(null)} />}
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

function ChangeRolesDialog({ person, directory, onClose }: { person: Person; directory: DirectoryView; onClose: () => void }) {
  const { refresh } = useSession();
  const grantable = directory.grantable ?? directory.roles;
  const roles = directory.roles.filter((role) => grantable.includes(role) || person.groups.includes(role));
  const reserved = directory.roles.filter((role) => !roles.includes(role));
  const [chosen, setChosen] = useState(() => new Set(person.groups));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const add = roles.filter((role) => chosen.has(role) && !person.groups.includes(role));
  const remove = roles.filter((role) => !chosen.has(role) && person.groups.includes(role));
  const changeGap = roleChangeGap(add, remove);
  const reasonGap = lengthHint(reason, MIN_REASON);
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
        {reserved.length > 0 && (
          <p className="text-muted-foreground text-xs">Only a security lead can make someone {reserved.map((role) => ROLE_NAMES[role] ?? role).join(", ")}.</p>
        )}
        <Textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={1000} placeholder="Why? This goes in the audit log." aria-label="Reason" aria-describedby="role-reason-hint" />
        <Hint id="role-reason-hint" className="-mt-2">{reasonGap}</Hint>
        <ErrorText>{problem}</ErrorText>
        <Hint>{changeGap}</Hint>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={busy || !!changeGap || !!reasonGap} onClick={submit}>
            Ask for approval
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
