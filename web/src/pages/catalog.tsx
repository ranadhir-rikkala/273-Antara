import { AppWindowIcon, BoxesIcon, CloudIcon, DatabaseIcon, FolderIcon, KeyRoundIcon, NetworkIcon, PlugZapIcon, SearchIcon, ServerIcon, ShieldAlertIcon, ZapIcon, type LucideIcon } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Empty, ErrorText, Page, PageHeader, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, postJson } from "@/lib/api";
import { usePolled } from "@/lib/session";
import { cn } from "@/lib/utils";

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
};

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
const RISK_TONE: Record<CatalogResource["risk"], Tone> = { low: "good", medium: "warn", high: "bad" };
const CONNECTOR: Record<string, string> = { kubernetes: "Live · Kubernetes RBAC", simulated: "Simulated grant" };

export function CatalogPage() {
  const { data, error } = usePolled(() => api<CatalogView>("/catalog"));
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
      <PageHeader title="Access catalog">
        <StatusBadge tone="good">Policy-routed</StatusBadge>
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-3xl text-sm leading-relaxed">
        Ask for access to cloud projects, virtual machines, the cluster, databases and apps. Each request is routed by risk: low-risk reads are
        approved by policy at once, high-risk systems go to a security lead, and everything else goes to your manager. Every grant is on a lease and
        is removed automatically when it ends.
      </p>
      <ErrorText>{error}</ErrorText>

      <div className="mb-8 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi icon={KeyRoundIcon} label="Resources" value={resources.length} />
        <Kpi icon={ZapIcon} label="Pre-approved for read" value={resources.filter((resource) => resource.auto_approve_read).length} />
        <Kpi icon={ShieldAlertIcon} label="High risk" value={resources.filter((resource) => resource.risk === "high").length} hint="security lead approves" />
        <Kpi icon={PlugZapIcon} label="Live connectors" value={resources.filter((resource) => resource.connector !== "simulated").length} />
      </div>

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
            <ResourceCard key={resource.resource_id} resource={resource} canRequest={!!data?.can_request} onAsk={() => setAsking(resource)} />
          ))}
        </div>
      )}
      {asking && <AskDialog resource={asking} onClose={() => setAsking(null)} />}
    </Page>
  );
}

function ResourceCard({ resource, canRequest, onAsk }: { resource: CatalogResource; canRequest: boolean; onAsk: () => void }) {
  const Icon = KIND_ICON[resource.kind] ?? KeyRoundIcon;
  return (
    <article className="bg-card/60 flex flex-col rounded-2xl border p-4">
      <div className="flex items-start gap-3">
        <span className="bg-accent flex size-9 shrink-0 items-center justify-center rounded-xl">
          <Icon className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="truncate font-semibold">{resource.name}</h3>
          <p className="text-muted-foreground line-clamp-2 text-xs leading-relaxed">{resource.description}</p>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <StatusBadge tone={RISK_TONE[resource.risk]}>{resource.risk} risk</StatusBadge>
        <StatusBadge tone={resource.connector === "simulated" ? "" : "good"}>{CONNECTOR[resource.connector] ?? resource.connector}</StatusBadge>
      </div>
      <dl className="mt-3 grid gap-1 text-xs">
        {(["read", "write"] as Role[]).map((role) => (
          <div key={role} className="flex gap-2">
            <dt className="text-faint w-10 shrink-0 capitalize">{role}</dt>
            <dd className={cn("text-muted-foreground", resource.paths[role].includes("policy") && "text-signal")}>{resource.paths[role]}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-auto pt-4">
        <Button size="sm" variant="outline" className="w-full rounded-full" disabled={!canRequest} onClick={onAsk} title={canRequest ? undefined : "Contractors ask their sponsor or the service desk"}>
          Request access
        </Button>
      </div>
    </article>
  );
}

function AskDialog({ resource, onClose }: { resource: CatalogResource; onClose: () => void }) {
  const [role, setRole] = useState<Role>("read");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState(false);

  const submit = async () => {
    setBusy(true);
    setProblem(null);
    try {
      await postJson(`/catalog/resources/${resource.resource_id}/requests`, { role, reason: reason.trim() });
      setSent(true);
    } catch (failure) {
      setProblem((failure as Error).message);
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
            {resource.paths[role]}. You will get a notification when it is decided, and you can follow it in <a className="underline" href="#requests" onClick={onClose}>My requests</a>.
          </p>
        ) : (
          <div className="grid gap-4">
            <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Access level">
              {(["read", "write"] as Role[]).map((choice) => (
                <button
                  key={choice}
                  type="button"
                  role="radio"
                  aria-checked={role === choice}
                  onClick={() => setRole(choice)}
                  className={cn("rounded-xl border px-3 py-2.5 text-start transition-colors", role === choice ? "border-foreground/40 bg-accent" : "hover:bg-accent/50")}
                >
                  <div className="text-sm font-medium capitalize">{choice}</div>
                  <div className="text-muted-foreground text-xs">{resource.paths[choice]}</div>
                </button>
              ))}
            </div>
            <Textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={1000} rows={3} placeholder="Why do you need it? Your approver reads this." aria-label="Reason" />
            <ErrorText>{problem}</ErrorText>
          </div>
        )}
        <DialogFooter>
          {sent ? (
            <Button className="rounded-full" onClick={onClose}>Done</Button>
          ) : (
            <>
              <Button variant="ghost" className="rounded-full" onClick={onClose}>Cancel</Button>
              <Button className="rounded-full" disabled={busy || reason.trim().length < 10} onClick={submit}>Send request</Button>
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
      className={cn("inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs transition-colors", active ? "bg-foreground text-background border-transparent" : "text-muted-foreground hover:bg-accent")}
    >
      {children}
    </button>
  );
}

function Kpi({ icon: Icon, label, value, hint }: { icon: LucideIcon; label: string; value: number; hint?: string }) {
  return (
    <div className="bg-card/60 rounded-2xl border px-4 py-3.5">
      <div className="text-faint flex items-center gap-1.5 text-xs">
        <Icon className="size-3.5" />
        {label}
      </div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
      {hint && <div className="text-faint text-xs">{hint}</div>}
    </div>
  );
}
