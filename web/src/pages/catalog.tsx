import { AppWindowIcon, BoxesIcon, CloudIcon, DatabaseIcon, FolderIcon, KeyRoundIcon, NetworkIcon, PlugZapIcon, SearchIcon, ServerIcon, ShieldAlertIcon, ZapIcon, type LucideIcon } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { RiskMark } from "@/components/num";
import { Empty, ErrorText, Hint, Metric, MetricStrip, Page, PageHeader, StatusBadge } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, postJson } from "@/lib/api";
import { lengthHint, MIN_REASON } from "@/lib/hints";
import { leaseText } from "@/lib/antara";
import { slaHours } from "@/lib/approvals";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { useApprovalSla } from "@/pages/approvals";

type Role = "read" | "write";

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
const CONNECTOR: Record<string, string> = { kubernetes: "Live · Kubernetes RBAC", simulated: "Simulated grant" };

export function CatalogPage() {
  const { data, error } = usePolled(() => api<CatalogView>("/catalog"));
  const operator = useSession().has("operators");
  const sla = useApprovalSla();
  const [kind, setKind] = useState("all");
  const [query, setQuery] = useState("");
  const [asking, setAsking] = useState<CatalogResource | null>(null);
  const resources = useMemo(() => data?.resources ?? [], [data]);
  const shown = resources.filter((resource) => {
    const text = `${resource.name} ${resource.description} ${resource.aliases.join(" ")}`.toLowerCase();
    return (kind === "all" || resource.kind === kind) && text.includes(query.trim().toLowerCase());
  });
  const kinds = KINDS.filter((item) => resources.some((resource) => resource.kind === item.key));

  return (
    <Page className="max-w-6xl">
      <PageHeader eyebrow="Workspace" title="Access catalog">
        <StatusBadge tone="good">Policy-routed</StatusBadge>
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        Ask for access to cloud projects, virtual machines, the cluster, databases and apps. Each card says who approves read and write for you, worked out
        from the resource's own policy. A step left undecided for {sla ? slaHours(sla) : "too long"} escalates. You choose how long you need it, and every grant is
        removed automatically when its lease ends.
      </p>
      <ErrorText>{error}</ErrorText>

      <MetricStrip>
        <Metric icon={KeyRoundIcon} label="Resources" value={resources.length} hint="you can ask for" />
        <Metric icon={ZapIcon} label="Pre-approved for read" value={resources.filter((resource) => resource.paths.read === AT_ONCE).length} hint="granted at once by policy" tone="good" />
        <Metric icon={ShieldAlertIcon} label="High risk" value={resources.filter((resource) => resource.risk === "high").length} hint="manager, then owner or security lead" />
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
        <Empty title="Nothing matches">Try another word or kind.</Empty>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {shown.map((resource) => (
            <ResourceCard key={resource.resource_id} resource={resource} canRequest={!!data?.can_request} showConnector={operator} onAsk={() => setAsking(resource)} />
          ))}
        </div>
      )}
      {asking && <AskDialog resource={asking} onClose={() => setAsking(null)} />}
    </Page>
  );
}

function ResourceCard({ resource, canRequest, showConnector, onAsk }: { resource: CatalogResource; canRequest: boolean; showConnector: boolean; onAsk: () => void }) {
  const Icon = KIND_ICON[resource.kind] ?? KeyRoundIcon;
  return (
    <article className="bg-card hover:shadow-raised flex flex-col rounded-2xl border p-4 transition-shadow">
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
        <span className="bg-muted/70 inline-flex h-6 items-center rounded-full border px-2.5"><RiskMark level={resource.risk} /></span>
        {(showConnector || resource.connector !== "simulated") && (
          <StatusBadge tone={resource.connector === "simulated" ? "" : "good"}>{CONNECTOR[resource.connector] ?? resource.connector}</StatusBadge>
        )}
      </div>
      <dl className="mt-3 grid gap-1 text-xs">
        {rolesFor(resource).map((role) => (
          <div key={role} className="flex gap-2">
            <dt className="text-faint w-10 shrink-0 capitalize">{role}</dt>
            <dd className={cn("text-muted-foreground", resource.paths[role] === AT_ONCE && "text-signal")}>{resource.paths[role]}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-auto pt-4">
        <Button size="sm" variant="outline" className="text-primary hover:bg-accent hover:text-primary w-full rounded-full" disabled={!canRequest} onClick={onAsk} title={canRequest ? undefined : "Contractors ask their sponsor or the service desk"}>
          Request access
        </Button>
      </div>
    </article>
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
