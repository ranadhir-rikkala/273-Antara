import { forwardRef, type CSSProperties, type FocusEvent } from "react";
import { cn } from "@/lib/utils";
import { labelOf, type ActionContext, type PersonAction } from "./actions";
import type { Person } from "./model";
import { Avatar, DepartmentChip, GroupBadge, badgeGroups } from "./person-bits";
import { usePersonStats } from "./stats";

type Props = {
  person: Person;
  context: ActionContext;
  actions: PersonAction[];
  style: CSSProperties;
  onAction: (action: PersonAction, person: Person) => void;
  onPointerEnter: () => void;
  onPointerLeave: () => void;
  onBlur: (event: FocusEvent<HTMLDivElement>) => void;
  onEscape: () => void;
};

export const HOVER_CARD_W = 296;

export const PersonHoverCard = forwardRef<HTMLDivElement, Props>(function PersonHoverCard(
  { person, context, actions, style, onAction, onPointerEnter, onPointerLeave, onBlur, onEscape },
  ref,
) {
  const stats = usePersonStats(person, context);
  const manager = person.manager_id ? context.org.byId.get(person.manager_id) : undefined;
  const direct = context.org.children.get(person.user_id)?.length ?? 0;
  const total = context.org.teamSize.get(person.user_id) ?? 0;
  const groups = badgeGroups(person.groups);
  const allowed = actions.filter((action) => action.when(person, context));
  const self = person.user_id === context.viewer?.user;
  return (
    <div
      ref={ref}
      role="dialog"
      aria-label={`${person.display_name}, ${person.title}`}
      className="bg-popover text-popover-foreground shadow-sheet animate-in fade-in-0 zoom-in-[0.97] absolute z-30 rounded-2xl border duration-150 motion-reduce:animate-none"
      style={{ width: HOVER_CARD_W, ...style }}
      onPointerEnter={onPointerEnter}
      onPointerLeave={onPointerLeave}
      onBlur={onBlur}
      onPointerDown={(event) => event.stopPropagation()}
      onWheel={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          onEscape();
        }
      }}
    >
      <div className="flex gap-3 p-4 pb-3">
        <Avatar name={person.display_name} department={person.department} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-[15px] leading-tight font-semibold">{person.display_name}</span>
            {self && <span className="bg-primary text-primary-foreground rounded-full px-1.5 text-[10px] leading-4 font-semibold">You</span>}
          </div>
          <div className="text-muted-foreground mt-0.5 text-xs leading-snug">{person.title || "No title"}</div>
          <DepartmentChip department={person.department} className="mt-2" />
        </div>
      </div>
      <dl className="grid grid-cols-[84px_1fr] gap-x-3 gap-y-2 border-t px-4 py-3 text-xs">
        <dt className="text-faint">Reports to</dt>
        <dd className="min-w-0 truncate">{manager ? manager.display_name : <span className="text-muted-foreground">Nobody: top of the company</span>}</dd>
        <dt className="text-faint">Team</dt>
        <dd className="tabular-nums">{direct ? `${direct} direct · ${total} in total` : <span className="text-muted-foreground">No reports</span>}</dd>
        <dt className="text-faint">Roles</dt>
        <dd className="flex flex-wrap gap-1">{groups.length ? groups.map((group) => <GroupBadge key={group} group={group} />) : <span className="text-muted-foreground">User</span>}</dd>
        <dt className="text-faint">Access</dt>
        <dd className="tabular-nums">
          <Stat value={stats.grants} loading={stats.loading} one="active grant" many="active grants" hidden="Only they, their managers and security can see this" />
        </dd>
        <dt className="text-faint">Pending</dt>
        <dd className="tabular-nums">
          <Stat value={stats.pending} loading={stats.loading} one="request waiting" many="requests waiting" hidden="None you can see" warn />
        </dd>
      </dl>
      {allowed.length > 0 && (
        <div className="flex flex-col gap-0.5 border-t p-1.5">
          {allowed.map((action) => (
            <button
              key={action.key}
              type="button"
              onClick={() => onAction(action, person)}
              className={cn(
                "hover:bg-accent focus-visible:bg-accent flex h-8 items-center gap-2.5 rounded-xl px-2.5 text-start text-[13px] outline-none transition-colors",
                action.tone === "danger" ? "text-destructive" : "text-foreground",
              )}
            >
              <action.icon className={cn("size-4", action.tone === "danger" ? "text-destructive" : "text-muted-foreground")} aria-hidden />
              {labelOf(action, person, context)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
});

function Stat({ value, loading, one, many, hidden, warn = false }: { value: number | null; loading: boolean; one: string; many: string; hidden: string; warn?: boolean }) {
  if (loading) return <span className="bg-muted inline-block h-3 w-20 animate-pulse rounded-full align-middle" />;
  if (value === null) return <span className="text-muted-foreground">{hidden}</span>;
  return (
    <span className={cn(warn && value > 0 && "text-waiting font-medium")}>
      <b className="font-semibold">{value}</b> {value === 1 ? one : many}
    </span>
  );
}
