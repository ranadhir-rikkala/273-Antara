import { ChevronRightIcon, KeyRoundIcon, SirenIcon, TicketIcon } from "lucide-react";
import { createContext, useContext, useState, type ReactNode } from "react";
import { ApprovalStepper, currentStep, SlaCountdown } from "@/components/approval-timeline";
import { TimeLeft } from "@/components/num";
import { Empty, ErrorText, Filter, List, Page, PageHeader, StatusBadge } from "@/components/page";
import { usePeopleNames } from "@/components/person";
import { requestTone, usePreview, type RequestItem } from "@/components/preview";
import { api } from "@/lib/api";
import { DATE_TIME, leaseText, minutesAgo } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type { RequestItem };

const DAY = 86400;

const KINDS = {
  access: { name: "Access request", icon: KeyRoundIcon, label: "Your reason" },
  ticket: { name: "Ticket", icon: TicketIcon, label: "Latest reply" },
  incident: { name: "Incident", icon: SirenIcon, label: "Latest update" },
};

function detailLabel(item: RequestItem, label: string, user: string, nameOf: (id: string) => string): string {
  if (!item.detail_by) return label;
  return item.detail_by === user ? "Your latest reply" : `Latest reply from ${nameOf(item.detail_by)}`;
}

type Polled = { data: RequestItem[] | null; error: string | null };
const RequestsContext = createContext<Polled | null>(null);

export function RequestsProvider({ children }: { children: ReactNode }) {
  const polled = usePolled(() => api<RequestItem[]>("/me/requests"));
  return <RequestsContext.Provider value={polled}>{children}</RequestsContext.Provider>;
}

export function useRequests(): Polled {
  const shared = useContext(RequestsContext);
  const own = usePolled(shared ? null : () => api<RequestItem[]>("/me/requests"));
  return shared ?? own;
}

export function RequestsPage() {
  const [show, setShow] = useState<"all" | "open">("all");
  const { data: items, error } = useRequests();
  const { openRequest } = usePreview();
  const user = useSession().identity?.user || "";
  const nameOf = usePeopleNames();
  const shown = (items || []).filter((item) => show === "all" || item.open);

  return (
    <Page>
      <PageHeader eyebrow="Workspace" title="My requests">
        <Filter value={show} onChange={setShow} options={[["all", "All"], ["open", "Open"]]} />
      </PageHeader>
      <ErrorText>{error}</ErrorText>
      {items && !shown.length ? (
        <Empty title={items.length ? "Nothing open right now" : "No requests yet"}>
          {!items.length && "Ask the assistant for access, a ticket or to report an outage, and it shows up here."}
        </Empty>
      ) : (
        <List>
          {shown.map((item) => {
            const kind = KINDS[item.kind] ?? KINDS.ticket;
            const when = item.updated_at ? `Updated ${minutesAgo(item.updated_at)}` : null;
            const until = item.expires_at ? `Until ${DATE_TIME.format(new Date(item.expires_at))}` : null;
            const step = currentStep(item.chain);
            return (
              <li key={`${item.kind}-${item.id}`} className={cn("request", !item.open && "closed")}>
                <button type="button" onClick={() => openRequest(item)} className="hover:bg-accent/60 group flex w-full items-start gap-4 px-5 py-4 text-start transition-colors">
                  <kind.icon className={cn("text-muted-foreground mt-0.5 size-4 shrink-0", !item.open && "text-faint")} />
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span className={cn("font-medium", !item.open && "text-muted-foreground")}>{item.title}</span>
                    </div>
                    {item.detail && (
                      <p className="text-muted-foreground line-clamp-2 text-sm">
                        <span className="text-faint">{detailLabel(item, kind.label, user, nameOf)}: </span>
                        {item.kind === "access" ? item.detail : `“${item.detail}”`}
                      </p>
                    )}
                    {item.chain && item.chain.steps.length > 0 && <ApprovalStepper chain={item.chain} className="py-0.5" />}
                    {item.note && (
                      <p className="text-muted-foreground text-sm">
                        <span className="text-faint">Approver's note: </span>
                        {item.note}
                      </p>
                    )}
                    <p className="text-faint flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                      <span>{kind.name}{item.kind === "ticket" ? ` ${item.id}` : ""}</span>
                      {item.requested_seconds ? <span>Asked for {leaseText(item.requested_seconds)}</span> : null}
                      {when && <span>{when}</span>}
                      {until && <span>{until}</span>}
                      {item.open && step && <SlaCountdown step={step} />}
                      {item.open && item.expires_at && <TimeLeft seconds={(new Date(item.expires_at).getTime() - Date.now()) / 1000} warnWithin={DAY} late="over" />}
                    </p>
                  </div>
                  <StatusBadge tone={requestTone(item.status)} className="state">{item.status}</StatusBadge>
                  <ChevronRightIcon className="text-faint mt-1 size-4 shrink-0 transition-transform group-hover:translate-x-0.5" />
                </button>
              </li>
            );
          })}
        </List>
      )}
    </Page>
  );
}
