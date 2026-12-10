import { CircleSlashIcon, TimerOffIcon } from "lucide-react";
import { ActionList } from "@/components/insights/charts";
import { ago } from "@/components/insights/format";
import { Num, TimeLeft } from "@/components/num";
import { List, StatusBadge } from "@/components/page";
import { requestTone } from "@/components/preview";
import { api } from "@/lib/api";
import { remaining } from "@/lib/numerals";
import { usePolled } from "@/lib/session";
import { useRequests } from "@/pages/requests";
import { Band, Clear, Kpi, listTone, Loading, Pane, secondsUntil, Strip, WEEK } from "./frame";

export type MyGrant = { grant_id: string; system: string; role: string; connector: string | null; granted_at: string; expires_at: string | null };

export function useMyGrants() {
  return usePolled(() => api<MyGrant[]>("/catalog/grants"));
}

export function MyHome() {
  const { data: requests } = useRequests();
  const { data: grants } = useMyGrants();
  if (!requests || !grants) return <Loading />;
  const open = requests.filter((item) => item.open);
  const waiting = open.filter((item) => item.status.startsWith("Waiting"));
  const ending = grants
    .map((grant) => ({ grant, left: secondsUntil(grant.expires_at) }))
    .filter((row): row is { grant: MyGrant; left: number } => row.left != null && row.left < WEEK)
    .sort((a, b) => a.left - b.left);
  const leased = grants.filter((grant) => grant.expires_at).length;
  const denied = requests.filter((item) => !item.open && /^(Denied|Expired)/.test(item.status) && (secondsUntil(item.updated_at) ?? -Infinity) > -WEEK);
  const actions = [
    ...ending.map(({ grant, left }) => ({
      key: grant.grant_id,
      tone: listTone(remaining(left, 2 * 86400).tone),
      title: `${grant.role} on ${grant.system}`,
      detail: "Ask again from the catalog if you still need it; otherwise it is removed on its own",
      when: <TimeLeft seconds={left} warnWithin={2 * 86400} late="over" />,
      href: "#catalog",
    })),
    ...denied.map((item) => ({
      key: `${item.kind}-${item.id}`,
      tone: "" as const,
      icon: item.status.startsWith("Denied") ? { icon: CircleSlashIcon, label: "Turned down" } : { icon: TimerOffIcon, label: "Expired" },
      title: item.title,
      detail: item.note ? `Approver's note: ${item.note}` : `${item.status}. Open it to see why.`,
      when: item.updated_at ? ago(item.updated_at) : undefined,
      href: "#requests",
    })),
  ];
  return (
    <div className="grid gap-7">
      <Strip>
        <Kpi label="Open requests" value={<Num value={open.length} />} foot={<><Num value={waiting.length} plain /> waiting for an approver</>} />
        <Kpi label="Access you hold" value={<Num value={grants.length} />} foot={<><Num value={leased} plain /> end on their own</>} />
        <Kpi
          label="Ending within 7 days"
          value={<Num value={ending.length} />}
          tone={ending.length ? "warn" : "good"}
          foot={ending.length ? <>soonest in <Num value={ending[0].left} kind="duration" /></> : "nothing ends this week"}
        />
      </Strip>
      <Band label="Needs your action">
        <Pane title="Coming up for you" count={actions.length} tone={actions.length ? "warn" : "good"} about="Access about to end and requests that were turned down this week.">
          {actions.length ? <ActionList items={actions} empty="" /> : <Clear>Nothing needs you. Your access is in order.</Clear>}
        </Pane>
      </Band>
      {(grants.length > 0 || requests.length > 0) && (
        <Band label="Detail" className="lg:grid-cols-2">
          {grants.length > 0 && (
            <Pane title="Your access" count={grants.length} link={{ label: "Catalog", href: "#catalog" }} about="Every live grant, soonest to end first.">
              <List>
                {[...grants]
                  .sort((a, b) => (secondsUntil(a.expires_at) ?? Infinity) - (secondsUntil(b.expires_at) ?? Infinity))
                  .map((grant) => (
                    <li key={grant.grant_id} className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                      <span className="min-w-0">
                        <span className="block truncate text-sm">{grant.system}</span>
                        <span className="text-muted-foreground block text-xs">{grant.role} · {grant.connector ? "live on the real system" : "simulated"} · granted {ago(grant.granted_at)}</span>
                      </span>
                      {grant.expires_at ? <TimeLeft seconds={secondsUntil(grant.expires_at)} warnWithin={2 * 86400} late="over" /> : <span className="text-faint text-xs">standing</span>}
                    </li>
                  ))}
              </List>
            </Pane>
          )}
          {requests.length > 0 && (
            <Pane title="Recent requests" link={{ label: "All requests", href: "#requests" }} about="Your latest asks and where each one stands.">
              <List>
                {requests.slice(0, 6).map((item) => (
                  <li key={`${item.kind}-${item.id}`} className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                    <span className="min-w-0">
                      <span className="block truncate text-sm">{item.title}</span>
                      {item.updated_at && <span className="text-faint block text-xs">updated {ago(item.updated_at)}</span>}
                    </span>
                    <StatusBadge tone={requestTone(item.status)}>{item.status}</StatusBadge>
                  </li>
                ))}
              </List>
            </Pane>
          )}
        </Band>
      )}
    </div>
  );
}
