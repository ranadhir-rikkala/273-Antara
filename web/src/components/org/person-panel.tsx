import { ChevronRightIcon, ExternalLinkIcon, KeyRoundIcon, LocateFixedIcon } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DATE_TIME, ROLE_NAMES, leaseText } from "@/lib/antara";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { canSeeAccess, labelOf, type ActionContext, type PersonAction, type ProfileTab } from "./actions";
import { chainOf, type Person } from "./model";
import { Avatar, DepartmentChip, GroupBadge, badgeGroups } from "./person-bits";
import { personAccess, usePersonStats, type PersonAccess } from "./stats";

type Props = {
  id: string | null;
  tab: ProfileTab;
  onTab: (tab: ProfileTab) => void;
  context: ActionContext;
  actions: PersonAction[];
  onAction: (action: PersonAction, person: Person) => void;
  onSelect: (id: string) => void;
  onLocate: (id: string) => void;
  onClose: () => void;
};

const RISK_TONE: Record<string, Tone> = { low: "good", medium: "warn", high: "bad" };

export function PersonPanel({ id, tab, onTab, context, actions, onAction, onSelect, onLocate, onClose }: Props) {
  const person = id ? context.org.byId.get(id) : undefined;
  return (
    <Sheet open={!!person} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" className="w-full gap-0 overflow-y-auto p-0 sm:max-w-md">
        {person && <Profile person={person} tab={tab} onTab={onTab} context={context} actions={actions} onAction={onAction} onSelect={onSelect} onLocate={onLocate} />}
      </SheetContent>
    </Sheet>
  );
}

function Profile({ person, tab, onTab, context, actions, onAction, onSelect, onLocate }: Omit<Props, "id" | "onClose"> & { person: Person }) {
  const { org } = context;
  const stats = usePersonStats(person, context);
  const manager = person.manager_id ? org.byId.get(person.manager_id) : undefined;
  const reports = (org.children.get(person.user_id) ?? []).map((kid) => org.byId.get(kid)!).filter(Boolean);
  const line = chainOf(org, person.user_id).reverse().map((boss) => org.byId.get(boss)!).filter(Boolean);
  const groups = badgeGroups(person.groups);
  const self = person.user_id === context.viewer?.user;
  const allowed = actions.filter((action) => action.key !== "view-access" && action.when(person, context));
  return (
    <>
      <SheetHeader className="gap-0 border-b p-6 pe-12">
        <div className="flex items-start gap-4">
          <Avatar name={person.display_name} department={person.department} size="lg" />
          <div className="min-w-0 flex-1">
            <SheetTitle className="font-display flex items-center gap-2 text-xl leading-tight font-[560]">
              <span className="truncate">{person.display_name}</span>
              {self && <span className="bg-primary text-primary-foreground rounded-full px-1.5 font-sans text-[10px] leading-4 font-semibold">You</span>}
            </SheetTitle>
            <SheetDescription className="mt-0.5">{person.title || "No title"}</SheetDescription>
            <div className="mt-2.5 flex flex-wrap items-center gap-1">
              <DepartmentChip department={person.department} />
              {groups.map((group) => (
                <GroupBadge key={group} group={group} />
              ))}
            </div>
          </div>
        </div>
        <dl className="bg-muted/60 mt-5 grid grid-cols-3 divide-x rounded-xl border text-center">
          <Fact label="Direct reports" value={reports.length} />
          <Fact label="Active grants" value={stats.loading ? "…" : (stats.grants ?? "—")} />
          <Fact label="Waiting" value={stats.loading ? "…" : (stats.pending ?? "—")} warn={!!stats.pending} />
        </dl>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button size="sm" variant="outline" className="rounded-full" onClick={() => onLocate(person.user_id)}>
            <LocateFixedIcon /> Show on chart
          </Button>
          {allowed.map((action) => (
            <Button
              key={action.key}
              size="sm"
              variant="outline"
              className={cn("rounded-full", action.tone === "danger" && "text-destructive hover:text-destructive")}
              onClick={() => onAction(action, person)}
            >
              <action.icon /> {labelOf(action, person, context)}
            </Button>
          ))}
        </div>
      </SheetHeader>

      <Tabs value={tab} onValueChange={(value) => onTab(value as ProfileTab)} className="gap-0 p-6 pt-4">
        <TabsList variant="line" className="mb-4">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="access">Access</TabsTrigger>
        </TabsList>
        <TabsContent value="overview" className="grid gap-6">
          <Block title="Reporting line">
            {line.length ? (
              <ol className="grid gap-1">
                {line.map((boss, index) => (
                  <li key={boss.user_id} style={{ paddingInlineStart: index * 14 }}>
                    <PersonRow person={boss} onSelect={onSelect} />
                  </li>
                ))}
                <li style={{ paddingInlineStart: line.length * 14 }} className="flex items-center gap-2.5 px-2 py-1.5">
                  <Avatar name={person.display_name} department={person.department} size="sm" />
                  <span className="text-sm font-semibold">{person.display_name}</span>
                </li>
              </ol>
            ) : (
              <p className="text-muted-foreground text-sm">Top of the company; nobody above.</p>
            )}
          </Block>
          <Block title={`Direct reports${reports.length ? ` · ${reports.length}` : ""}`}>
            {reports.length ? (
              <ul className="grid gap-1">
                {reports.map((report) => (
                  <li key={report.user_id}>
                    <PersonRow person={report} onSelect={onSelect} extra={org.teamSize.get(report.user_id) ? `${org.teamSize.get(report.user_id)} in team` : undefined} />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-muted-foreground text-sm">No one reports to {person.display_name.split(" ")[0]}.</p>
            )}
          </Block>
          <Block title="Details">
            <dl className="grid grid-cols-[110px_1fr] gap-x-3 gap-y-2 text-sm">
              <dt className="text-faint">Manager</dt>
              <dd>{manager ? <button type="button" className="hover:underline" onClick={() => onSelect(manager.user_id)}>{manager.display_name}</button> : "—"}</dd>
              <dt className="text-faint">Roles</dt>
              <dd>{person.groups.map((group) => ROLE_NAMES[group] ?? group).join(", ") || "—"}</dd>
              <dt className="text-faint">Sign-in name</dt>
              <dd className="font-mono text-xs leading-5">{person.user_id}</dd>
              <dt className="text-faint">Source</dt>
              <dd>{person.source === "ad" ? "Active Directory" : "Built-in directory"}</dd>
            </dl>
          </Block>
        </TabsContent>
        <TabsContent value="access">
          <AccessList person={person} context={context} />
        </TabsContent>
      </Tabs>
    </>
  );
}

function AccessList({ person, context }: { person: Person; context: ActionContext }) {
  const { tick } = useSession();
  const allowed = canSeeAccess(person, context);
  const viewer = context.viewer?.user ?? "";
  const [view, setView] = useState<{ id: string; data: PersonAccess | null; error: string | null }>({ id: "", data: null, error: null });
  useEffect(() => {
    if (!allowed || !viewer) return;
    let live = true;
    personAccess(viewer, person.user_id).then(
      (data) => live && setView({ id: person.user_id, data, error: null }),
      (failure: Error) => live && setView({ id: person.user_id, data: null, error: failure.message }),
    );
    return () => {
      live = false;
    };
  }, [allowed, viewer, person.user_id, tick]);
  if (!allowed) return <p className="text-muted-foreground text-sm leading-relaxed">Only {person.display_name.split(" ")[0]}, their managers, the service desk and security can see this access.</p>;
  const current = view.id === person.user_id ? view : { data: null, error: null };
  if (current.error) return <p className="text-destructive text-sm">{current.error}</p>;
  if (!current.data) return <div className="grid gap-2">{[0, 1, 2].map((index) => <div key={index} className="bg-muted h-14 animate-pulse rounded-xl" />)}</div>;
  const grants = current.data.grants;
  if (!grants.length)
    return (
      <div className="text-muted-foreground flex flex-col items-center gap-2 rounded-xl border border-dashed px-4 py-8 text-center text-sm">
        <KeyRoundIcon className="text-faint size-5" />
        No live access right now.
      </div>
    );
  return (
    <ul className="grid gap-2">
      {grants.map((grant) => (
        <li key={grant.grant_id} className="bg-card flex items-start gap-3 rounded-xl border px-3.5 py-3">
          <span className="bg-accent text-primary mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg">
            <KeyRoundIcon className="size-4" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="truncate text-sm font-medium">{grant.system}</span>
              <span className="text-muted-foreground bg-muted rounded-full px-1.5 text-[11px] font-medium capitalize">{grant.role}</span>
            </div>
            <div className="text-faint mt-0.5 text-xs">
              {grant.granted_at && <>since {DATE_TIME.format(new Date(grant.granted_at))}</>}
              {grant.expires_at && <> · ends in {leaseText(Math.max(60, (new Date(grant.expires_at).getTime() - Date.now()) / 1000))}</>}
              {!grant.expires_at && <> · no end date</>}
            </div>
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1.5">
            {grant.risk && <StatusBadge tone={RISK_TONE[grant.risk] ?? ""}>{grant.risk}</StatusBadge>}
            {grant.console_url && (
              <a href={grant.console_url} target="_blank" rel="noreferrer" className="text-primary inline-flex items-center gap-1 text-xs hover:underline">
                Console <ExternalLinkIcon className="size-3" />
              </a>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

function Fact({ label, value, warn = false }: { label: string; value: number | string; warn?: boolean }) {
  return (
    <div className="px-2 py-2.5">
      <dd className={cn("text-lg leading-6 font-semibold tabular-nums", warn && "text-waiting")}>{value}</dd>
      <dt className="text-faint text-[11px]">{label}</dt>
    </div>
  );
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-faint mb-2 text-[11px] font-medium tracking-[0.08em] uppercase">{title}</h3>
      {children}
    </section>
  );
}

function PersonRow({ person, onSelect, extra }: { person: Person; onSelect: (id: string) => void; extra?: string }) {
  return (
    <button type="button" onClick={() => onSelect(person.user_id)} className="hover:bg-accent group flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-start transition-colors">
      <Avatar name={person.display_name} department={person.department} size="sm" />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{person.display_name}</span>
        <span className="text-muted-foreground block truncate text-xs">{person.title}</span>
      </span>
      {extra && <span className="text-faint text-xs tabular-nums">{extra}</span>}
      <ChevronRightIcon className="text-faint size-4 opacity-0 transition-opacity group-hover:opacity-100" aria-hidden />
    </button>
  );
}
