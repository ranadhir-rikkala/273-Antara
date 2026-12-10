import { BellIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { api, postJson } from "@/lib/api";
import { waitedFor } from "@/lib/antara";
import { noticeFoot, noticeOutcome } from "@/lib/approvals";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type Notice = { notification_id: number; kind: string; title: string; body: string; link: string; read: boolean; created_at: string; outcome?: string | null; outcome_detail?: string | null };

const OUTCOME_LOOK: Record<string, string> = {
  Approved: "text-signal border-signal/30 bg-signal/[0.06]",
  Denied: "text-destructive border-destructive/25 bg-destructive/[0.05]",
  Expired: "text-muted-foreground border-border bg-muted",
  Escalated: "text-waiting border-waiting/30 bg-waiting/[0.06]",
  Withdrawn: "text-muted-foreground border-border bg-muted",
};
type Bell = { items: Notice[]; unread: number };

export function NotificationBell() {
  const { refresh } = useSession();
  const { data } = usePolled(() => api<Bell>("/notifications"));
  const items = data?.items || [];
  const unread = data?.unread || 0;

  const markAll = async () => {
    await postJson("/notifications/read", {});
    refresh();
  };
  const follow = async (notice: Notice) => {
    if (!notice.read) await postJson("/notifications/read", { ids: [notice.notification_id] });
    if (notice.link) location.hash = notice.link.replace(/^#/, "");
    refresh();
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" className="text-muted-foreground relative size-8" aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}>
          <BellIcon />
          {unread > 0 && (
            <span className="bg-waiting text-background absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-semibold tabular-nums">
              {unread > 9 ? "9+" : unread}
            </span>
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-[22rem]">
        <DropdownMenuLabel className="flex items-center justify-between">
          <span>Notifications</span>
          {unread > 0 && (
            <button type="button" className="text-muted-foreground hover:text-foreground text-xs font-normal" onClick={markAll}>
              Mark all read
            </button>
          )}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {items.length === 0 ? (
          <p className="text-faint px-2 py-6 text-center text-sm">Nothing yet. Approvals and role changes show up here.</p>
        ) : (
          <div className="max-h-[26rem] overflow-y-auto">
            {items.slice(0, 20).map((notice) => {
              const outcome = noticeOutcome(notice);
              const fresh = !notice.read && !outcome;
              return (
                <DropdownMenuItem key={notice.notification_id} onSelect={() => follow(notice)} className={cn("flex flex-col items-start gap-0.5 py-2", outcome && "decided opacity-70")}>
                  <span className="flex w-full items-start gap-2">
                    <i className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", fresh ? "bg-waiting" : "bg-transparent")} aria-hidden />
                    <span className={cn("flex-1 text-sm leading-snug", fresh && "font-medium", outcome && "text-muted-foreground")}>{notice.title}</span>
                    {outcome && <span className={cn("shrink-0 rounded-full border px-1.5 py-px text-[10px] font-medium", OUTCOME_LOOK[outcome])}>{outcome}</span>}
                  </span>
                  {notice.body && <span className="text-muted-foreground line-clamp-2 ps-3.5 text-xs">{notice.body}</span>}
                  <span className="text-faint ps-3.5 text-[11px]">
                    {waitedFor(notice.created_at)} ago{outcome ? ` · ${noticeFoot(notice)}` : ""}
                  </span>
                </DropdownMenuItem>
              );
            })}
          </div>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
