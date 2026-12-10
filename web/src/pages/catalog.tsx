import {
  AppWindowIcon,
  BoxesIcon,
  CloudIcon,
  DatabaseIcon,
  FolderIcon,
  HourglassIcon,
  InfoIcon,
  KeyRoundIcon,
  Loader2Icon,
  NetworkIcon,
  PlugZapIcon,
  SearchIcon,
  ServerIcon,
  ShieldAlertIcon,
  ShieldCheckIcon,
  ShieldIcon,
  ShieldXIcon,
  UnplugIcon,
  ZapIcon,
  type LucideIcon,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { useMyGrants } from "@/components/home/me";
import { RiskMark } from "@/components/num";
import { Empty, ErrorText, Filter, Hint, Metric, MetricStrip, Page, PageHeader, StatusBadge } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, postJson } from "@/lib/api";
import { lengthHint, MIN_REASON } from "@/lib/hints";
import { leaseText } from "@/lib/antara";
import { slaHours } from "@/lib/approvals";
import { askLabel, endsIn, endsSoon, holdingsOf, isMine, platformOf, proofOf, sponsorOf, whoRequests, type HeldGrant, type Holding, type Proof, type Role } from "@/lib/catalog";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { useApprovalSla } from "@/pages/approvals";
import { useRequests } from "@/pages/requests";

export type CatalogResource = {
  resource_id: string;
  name: string;
  kind: string;
  risk: "low" | "medium" | "high";
  aliases: string[];
  auto_approve_read: boolean;
  owner_group: string;
  connector: string;
  description: string;
  paths: Record<Role, string>;
  eligible_roles?: Role[];
  durations?: Partial<Record<Role, { label: string; seconds: number }[]>>;
};

const AT_ONCE = "Approved at once by policy";

function rolesFor(resource: CatalogResource): Role[] {
  return resource.eligible_roles?.length ? resource.eligible_roles : ["read", "write"];
}

function defaultLease(choices: { seconds: number }[]): number | null {
  if (!choices.length) return null;
  const week = choices.find((choice) => choice.seconds === 7 * 86400);
  return (week ?? choices[choices.length - 1]).seconds;
}

type CatalogView = { resources: CatalogResource[]; can_request: boolean };

const KINDS: { key: string; label: string; icon: LucideIcon }[] = [
  { key: "cloud", label: "Cloud", icon: CloudIcon },
  { key: "vm", label: "Virtual machines", icon: ServerIcon },
  { key: "kubernetes", label: "Kubernetes", icon: BoxesIcon },
  { key: "database", label: "Databases", icon: DatabaseIcon },
  { key: "saas", label: "Apps", icon: AppWindowIcon },
  { key: "network", label: "Network", icon: NetworkIcon },
  { key: "file-share", label: "File shares", icon: FolderIcon },
];
const KIND_ICON = Object.fromEntries(KINDS.map((kind) => [kind.key, kind.icon])) as Record<string, LucideIcon>;
const GOOGLE_IAM = "Live · Google Cloud IAM";
const CONNECTOR: Record<string, string> = {
  gcs: GOOGLE_IAM,
  bigquery: GOOGLE_IAM,
  pubsub: GOOGLE_IAM,
  compute: GOOGLE_IAM,
  kubernetes: "Live · Kubernetes RBAC",
  simulated: "No live connector",
};
const PROOF_ICON: Record<Proof["state"], LucideIcon> = { none: UnplugIcon, setup: HourglassIcon, unchecked: ShieldIcon, verified: ShieldCheckIcon, missing: ShieldXIcon };
const PROOF_TONE: Record<Proof["tone"], string> = { good: "text-signal", bad: "text-destructive", "": "text-muted-foreground" };

type Check = { busy?: boolean; error?: string; checked_at?: string; checked_live?: boolean };

export function CatalogPage() {
  const { data, error } = usePolled(() => api<CatalogView>("/catalog"));
  const { has, identity } = useSession();
  const operator = has("operators");
  const blocked = !!data && !data.can_request;
  const { data: directory } = usePolled(blocked ? () => api<{ people: { user_id: string; display_name: string; manager_id: string | null }[] }>("/directory") : null, [blocked]);
  const sla = useApprovalSla();
  const { data: grants } = useMyGrants();
  const { data: requests } = useRequests();
  const [kind, setKind] = useState("all");
  const [view, setView] = useState<"all" | "mine">("all");
  const [query, setQuery] = useState("");
  const [asking, setAsking] = useState<CatalogResource | null>(null);
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const resources = useMemo(() => data?.resources ?? [], [data]);
  const held = useMemo(() => holdingsOf(resources, grants, requests), [resources, grants, requests]);
  const mine = resources.filter((resource) => isMine(held[resource.resource_id])).length;
  const shown = resources.filter((resource) => {
    const text = `${resource.name} ${resource.description} ${resource.aliases.join(" ")}`.toLowerCase();
    const inView = view === "all" || isMine(held[resource.resource_id]);
    return inView && (kind === "all" || resource.kind === kind) && text.includes(query.trim().toLowerCase());
  });

  const verify = async (grant: HeldGrant) => {
    const id = grant.grant_id;
    setChecks((current) => ({ ...current, [id]: { ...current[id], busy: true, error: undefined } }));
    try {
      const result = await postJson<{ live: boolean; checked_at: string }>(`/catalog/grants/${encodeURIComponent(id)}/verify`);
      setChecks((current) => ({ ...current, [id]: { checked_at: result.checked_at, checked_live: result.live } }));
    } catch (failure) {
      setChecks((current) => ({ ...current, [id]: { ...current[id], busy: false, error: (failure as Error).message } }));
    }
  };
  const kinds = KINDS.filter((item) => resources.some((resource) => resource.kind === item.key));

  return (
    <Page className="max-w-6xl">
      <PageHeader eyebrow="Workspace" title="Access catalog">
        <StatusBadge tone="good">Policy-routed</StatusBadge>
        <Filter value={view} onChange={setView} options={[["all", "All resources"], ["mine", `My access · ${mine}`]]} />
      </PageHeader>
      <p className={cn("text-muted-foreground -mt-4 max-w-3xl text-sm leading-relaxed", blocked ? "mb-4" : "mb-7")}>
        {blocked ? (
          "Cloud projects, virtual machines, the cluster, databases and apps in the catalog. Access granted to you shows on its card with the date it ends, and is removed automatically when its lease runs out."
        ) : (
          <>
            Ask for access to cloud projects, virtual machines, the cluster, databases and apps. Each card says who approves read and write for you, worked out
            from the resource's own policy. A step left undecided for {sla ? slaHours(sla) : "too long"} escalates. You choose how long you need it, and every grant is
            removed automatically when its lease ends.
          </>
        )}
      </p>
      <ErrorText>{error}</ErrorText>
      {blocked && (
        <p role="note" className="bg-accent/50 border-primary/20 mb-6 flex max-w-3xl items-start gap-2.5 rounded-xl border px-4 py-3 text-sm leading-relaxed">
          <InfoIcon className="text-primary mt-0.5 size-4 shrink-0" aria-hidden />
          <span>
            {whoRequests(sponsorOf(directory?.people, identity?.user ?? ""))}{" "}
            <a href="#assistant" className="text-primary font-medium underline-offset-2 hover:underline">Open the assistant</a>
          </span>
        </p>
      )}

      <MetricStrip>
        <Metric icon={KeyRoundIcon} label="Resources" value={resources.length} hint={blocked ? "in the catalog" : "you can ask for"} />
        {blocked ? (
          <Metric icon={ShieldCheckIcon} label="Your access" value={mine} hint="granted to you" tone="good" />
        ) : (
          <Metric icon={ZapIcon} label="Pre-approved for read" value={resources.filter((resource) => resource.paths.read === AT_ONCE).length} hint="granted at once by policy" tone="good" />
        )}
        <Metric icon={ShieldAlertIcon} label="High risk" value={resources.filter((resource) => resource.risk === "high").length} hint={blocked ? "need more than one approver" : "manager, then owner or security lead"} />
        <Metric icon={PlugZapIcon} label="Live connectors" value={resources.filter((resource) => resource.connector !== "simulated").length} hint="grant for real, then revoke" />
      </MetricStrip>

      <div className="mb-5 flex flex-wrap items-center gap-2">
        <div className="relative me-2 min-w-56 flex-1 md:max-w-xs">
          <SearchIcon className="text-faint pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
          <Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search resources" className="h-9 rounded-full ps-9" aria-label="Search resources" />
        </div>
        <Chip active={kind === "all"} onClick={() => setKind("all")}>All</Chip>
        {kinds.map((item) => (
          <Chip key={item.key} active={kind === item.key} onClick={() => setKind(item.key)}>
            <item.icon className="size-3.5" />
            {item.label}
          </Chip>
        ))}
      </div>

      {data && !shown.length ? (
        view === "mine" && !mine ? (
          <Empty title="You hold no access yet" icon={KeyRoundIcon}>
            Request access to a resource and it shows here while it waits for approval, then with its end date once it is granted.
          </Empty>
        ) : (
          <Empty title="Nothing matches">Try another word or kind.</Empty>
        )
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {shown.map((resource) => (
            <ResourceCard
              key={resource.resource_id}
              resource={resource}
              holding={held[resource.resource_id]}
              checks={checks}
              onVerify={verify}
              canRequest={!!data?.can_request}
              showConnector={operator}
              onAsk={() => setAsking(resource)}
            />
          ))}
        </div>
      )}
      {asking && <AskDialog resource={asking} onClose={() => setAsking(null)} />}
    </Page>
  );
}

type CardProps = {
  resource: CatalogResource;
  holding: Holding | undefined;
  checks: Record<string, Check>;
  onVerify: (grant: HeldGrant) => void;
  canRequest: boolean;
  showConnector: boolean;
  onAsk: () => void;
};

function ResourceCard({ resource, holding, checks, onVerify, canRequest, showConnector, onAsk }: CardProps) {
  const Icon = KIND_ICON[resource.kind] ?? KeyRoundIcon;
  const has = !!holding?.grants.length;
  const waiting = !!holding?.pending.length;
  return (
    <article className={cn("bg-card hover:shadow-raised flex flex-col rounded-2xl border p-4 transition-shadow", has && "border-signal/30")} aria-label={resource.name}>
      <div className="flex items-start gap-3">
        <span className="bg-accent text-primary flex size-9 shrink-0 items-center justify-center rounded-xl">
          <Icon className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="truncate font-semibold">{resource.name}</h3>
          <p className="text-muted-foreground line-clamp-2 text-xs leading-relaxed">{resource.description}</p>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {has && <StatusBadge tone="good">You have access</StatusBadge>}
        {waiting && <StatusBadge tone="warn">Pending</StatusBadge>}
        <span className="bg-muted/70 inline-flex h-6 items-center rounded-full border px-2.5"><RiskMark level={resource.risk} /></span>
        {(showConnector || resource.connector !== "simulated") && (
          <StatusBadge tone={resource.connector === "simulated" ? "" : "good"}>{CONNECTOR[resource.connector] ?? resource.connector}</StatusBadge>
        )}
      </div>
      {canRequest && (
        <dl className="mt-3 grid gap-1 text-xs">
          {rolesFor(resource).map((role) => (
            <div key={role} className="flex gap-2">
              <dt className="text-faint w-10 shrink-0 capitalize">{role}</dt>
              <dd className={cn("text-muted-foreground", resource.paths[role] === AT_ONCE && "text-signal")}>{resource.paths[role]}</dd>
            </div>
          ))}
        </dl>
      )}
      {(has || waiting) && holding && <YourAccess resource={resource} holding={holding} checks={checks} onVerify={onVerify} />}
      {canRequest && (
        <div className="mt-auto pt-4">
          <Button size="sm" variant="outline" className="text-primary hover:bg-accent hover:text-primary w-full rounded-full" onClick={onAsk}>
            {askLabel(rolesFor(resource), holding)}
          </Button>
        </div>
      )}
    </article>
  );
}

function YourAccess({ resource, holding, checks, onVerify }: { resource: CatalogResource; holding: Holding; checks: Record<string, Check>; onVerify: (grant: HeldGrant) => void }) {
  return (
    <section aria-label={`Your access to ${resource.name}`} className="bg-accent/40 border-primary/15 mt-3 grid gap-2.5 rounded-xl border px-3 py-2.5">
      <p className="text-faint text-[11px] font-medium tracking-[0.08em] uppercase">Your access</p>
      {holding.grants.map((grant) => {
        const check = checks[grant.grant_id];
        const seen = check?.checked_at ? { ...grant, checked_at: check.checked_at, checked_live: check.checked_live } : grant;
        return (
          <div key={grant.grant_id} className="grid gap-1">
            <p className="text-xs">
              <span className="font-medium capitalize">{grant.role}</span>
              <span className="text-faint"> · </span>
              <span className={cn(endsSoon(grant.expires_at) ? "text-waiting font-medium" : "text-muted-foreground")}>{endsIn(grant.expires_at)}</span>
            </p>
            <ProofLine resource={resource} grant={seen} check={check} onVerify={() => onVerify(grant)} />
          </div>
        );
      })}
      {holding.pending.map((ask) => (
        <p key={ask.id} className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 text-xs">
          <span className="min-w-0">
            <span className="font-medium capitalize">{ask.role}</span>
            <span className="text-faint"> · </span>
            <span className="text-waiting">{ask.status}</span>
          </span>
          <a href="#requests" className="text-primary font-medium underline-offset-2 hover:underline">
            Follow it<span className="sr-only"> in My requests</span>
          </a>
        </p>
      ))}
    </section>
  );
}

function ProofLine({ resource, grant, check, onVerify }: { resource: CatalogResource; grant: HeldGrant; check: Check | undefined; onVerify: () => void }) {
  const proof = proofOf(resource.connector, grant);
  const platform = platformOf(resource.connector);
  const busy = !!check?.busy;
  const ProofIcon = busy ? Loader2Icon : PROOF_ICON[proof.state];
  return (
    <div className="grid gap-1">
      <div className="flex items-start justify-between gap-2">
        <span className={cn("flex min-w-0 flex-1 items-start gap-1.5 py-1 text-xs leading-snug", busy ? "text-muted-foreground" : PROOF_TONE[proof.tone])} aria-live="polite">
          <ProofIcon className={cn("mt-px size-3.5 shrink-0", busy && "animate-spin")} aria-hidden />
          <span>
            {busy && platform ? `Checking ${platform.on} ${platform.name}…` : proof.text}
            {!busy && proof.when && <span className="text-muted-foreground block"><span className="sr-only">, </span>{proof.when}</span>}
          </span>
        </span>
        {proof.action && (
          <Button size="xs" variant="ghost" className="text-primary hover:bg-accent hover:text-primary shrink-0 rounded-full" disabled={busy} onClick={onVerify} aria-label={`${proof.action} for ${grant.role} access to ${resource.name}`}>
            {proof.action}
          </Button>
        )}
      </div>
      {check?.error && <p role="alert" className="text-destructive text-xs">{check.error}</p>}
    </div>
  );
}

function AskDialog({ resource, onClose }: { resource: CatalogResource; onClose: () => void }) {
  const roles = rolesFor(resource);
  const [role, setRole] = useState<Role>(roles[0]);
  const choices = resource.durations?.[role] ?? [];
  const [lease, setLease] = useState<number | null>(defaultLease(choices));
  const [reason, setReason] = useState("");
  const reasonGap = lengthHint(reason, MIN_REASON);
  const pick = (next: Role) => {
    setRole(next);
    const options = resource.durations?.[next] ?? [];
    setLease((current) => (options.some((choice) => choice.seconds === current) ? current : defaultLease(options)));
  };
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [sent, setSent] = useState(false);

  const submit = async () => {
    setBusy(true);
    setProblem(null);
    setWaiting(false);
    try {
      await postJson(`/catalog/resources/${resource.resource_id}/requests`, { role, reason: reason.trim(), ...(lease ? { lease_seconds: lease } : {}) });
      setSent(true);
    } catch (failure) {
      setProblem((failure as Error).message);
      setWaiting(failure instanceof ApiError && failure.status === 409);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Request access to {resource.name}</DialogTitle>
          <DialogDescription>{sent ? "Your request is on its way." : resource.description}</DialogDescription>
        </DialogHeader>
        {sent ? (
          <p className="text-sm leading-relaxed">
            {resource.paths[role]}{lease ? `, for ${leaseText(lease)}` : ""}. You will get a notification when it is decided, and you can follow it in <a className="underline" href="#requests" onClick={onClose}>My requests</a>.
          </p>
        ) : (
          <div className="grid gap-4">
            <div className={cn("grid gap-2", roles.length > 1 && "grid-cols-2")} role="radiogroup" aria-label="Access level">
              {roles.map((choice) => (
                <button
                  key={choice}
                  type="button"
                  role="radio"
                  aria-checked={role === choice}
                  onClick={() => pick(choice)}
                  className={cn("rounded-xl border px-3 py-2.5 text-start transition-colors", role === choice ? "border-primary/50 bg-accent ring-primary/15 ring-2" : "hover:bg-accent/50")}
                >
                  <div className="text-sm font-medium capitalize">{choice}</div>
                  <div className="text-muted-foreground text-xs">{resource.paths[choice]}</div>
                </button>
              ))}
            </div>
            {choices.length > 0 && (
              <div className="grid gap-1.5">
                <span className="text-muted-foreground text-xs" id="lease-label">How long do you need it?</span>
                <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-labelledby="lease-label">
                  {choices.map((choice) => (
                    <button
                      key={choice.seconds}
                      type="button"
                      role="radio"
                      aria-checked={lease === choice.seconds}
                      onClick={() => setLease(choice.seconds)}
                      className={cn("h-8 rounded-full border px-3 text-xs transition-colors", lease === choice.seconds ? "border-primary/50 bg-accent text-primary ring-primary/15 font-medium ring-2" : "text-muted-foreground hover:bg-accent/50")}
                    >
                      {choice.label}
                    </button>
                  ))}
                </div>
                <span className="text-faint text-xs">The approver may shorten it. It is removed automatically when it ends.</span>
              </div>
            )}
            <Textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={1000} rows={3} placeholder="Why do you need it? Your approver reads this." aria-label="Reason" aria-describedby="catalog-reason-hint" />
            <Hint id="catalog-reason-hint" className="-mt-2">{reasonGap}</Hint>
            <ErrorText>{problem}</ErrorText>
            {waiting && <a className="text-primary text-xs font-medium underline" href="#requests" onClick={onClose}>Open My requests</a>}
          </div>
        )}
        <DialogFooter>
          {sent ? (
            <Button className="rounded-full" onClick={onClose}>Done</Button>
          ) : (
            <>
              <Button variant="ghost" className="rounded-full" onClick={onClose}>Cancel</Button>
              <Button className="rounded-full" disabled={busy || !!reasonGap} onClick={submit}>Send request</Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn("inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs transition-colors", active ? "bg-accent text-primary border-primary/30 font-medium" : "bg-card text-muted-foreground hover:bg-accent hover:text-foreground")}
    >
      {children}
    </button>
  );
}
