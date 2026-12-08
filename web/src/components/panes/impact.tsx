import { ChartColumnIcon, FlaskConicalIcon, MinusIcon, TableIcon, TrendingDownIcon, TrendingUpIcon } from "lucide-react";
import { useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { percent } from "@/components/insights/format";
import { ErrorText } from "@/components/page";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { ImpactContext, load, REFRESH_TICKS, save, shift, useImpact, type Impact, type Metric, type Settings } from "./impact-data";

export function ImpactProvider({ children }: { children: ReactNode }) {
  const { tick, identity } = useSession();
  const [settings, setSettings] = useState(load);
  const [state, setState] = useState<{ key: string; data: Impact } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = `window=${settings.window}&minutes_per_ticket=${settings.minutesPerTicket}&hourly_cost=${settings.hourlyCost}`;
  const pulse = Math.floor(tick / REFRESH_TICKS);
  useEffect(() => {
    if (!identity) return;
    let live = true;
    api<Impact>(`/insights/impact?${key}`).then(
      (data) => live && (setState({ key, data }), setError(null)),
      (failure: Error) => live && setError(failure.message),
    );
    return () => {
      live = false;
    };
  }, [key, pulse, identity]);
  const update = useCallback((patch: Partial<Settings>) => {
    setSettings((current) => {
      const next = { ...current, ...patch };
      save(next);
      return next;
    });
  }, []);
  const value = useMemo(
    () => ({ data: state?.data ?? null, stale: state !== null && state.key !== key, error, settings, update }),
    [state, key, error, settings, update],
  );
  return <ImpactContext.Provider value={value}>{children}</ImpactContext.Provider>;
}

export function Standalone({ children }: { children: ReactNode }) {
  return useContext(ImpactContext) ? children : <ImpactProvider>{children}</ImpactProvider>;
}

export function SyntheticBadge({ share, full = false }: { share: number; full?: boolean }) {
  if (!(share > 0)) return null;
  const text = full ? "Includes synthetic demo history" : "Synthetic demo data";
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          className="text-waiting border-waiting/35 bg-waiting/8 inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-medium whitespace-nowrap outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          <FlaskConicalIcon className="size-3" aria-hidden />
          {text}
        </span>
      </TooltipTrigger>
      <TooltipContent side="bottom" className="max-w-64">
        {percent(share)} of the rows behind these figures are simulated Northwind Ledger history written by scripts/seed_history.py. Remove them with --purge.
      </TooltipContent>
    </Tooltip>
  );
}

export function Change({ item, className }: { item: Metric | undefined; className?: string }) {
  const moved = item && shift(item);
  if (!moved) return null;
  const up = (item.after ?? 0) > (item.before ?? 0);
  const Icon = item.after === item.before ? MinusIcon : up ? TrendingUpIcon : TrendingDownIcon;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-xs font-medium whitespace-nowrap tabular-nums",
        moved.good === true ? "text-signal" : moved.good === false ? "text-destructive" : "text-muted-foreground",
        className,
      )}
    >
      <Icon className="size-3.5" aria-hidden />
      {moved.text}
      <span className="sr-only">{moved.good === true ? "(better)" : moved.good === false ? "(worse)" : "(no change)"}</span>
    </span>
  );
}

export function Hollow({ children }: { children: ReactNode }) {
  return <p className="text-muted-foreground rounded-xl border border-dashed px-4 py-8 text-center text-xs">{children}</p>;
}

function TableToggle({ title, on, onChange }: { title: string; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <button
      type="button"
      onClick={() => onChange(!on)}
      aria-pressed={on}
      aria-label={on ? `Show ${title} as a chart` : `Show ${title} as a table`}
      className="text-muted-foreground hover:text-foreground hover:bg-accent flex h-7 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-[11px] transition-colors"
    >
      {on ? <ChartColumnIcon className="size-3.5" aria-hidden /> : <TableIcon className="size-3.5" aria-hidden />}
      {on ? "Chart" : "Table"}
    </button>
  );
}

export function Pane({
  title, why, table, empty, children, className,
}: {
  title: string;
  why: string;
  table?: (data: Impact) => ReactNode;
  empty?: (data: Impact) => string | null;
  children: (data: Impact) => ReactNode;
  className?: string;
}) {
  const { data, stale, error } = useImpact();
  const [asTable, setAsTable] = useState(false);
  const blank = data && empty ? empty(data) : null;
  const tabular = data && !blank && table ? table(data) : null;
  return (
    <figure
      aria-busy={stale || !data}
      className={cn("bg-background flex min-w-0 flex-col gap-3 rounded-2xl border px-4 pt-3.5 pb-3 transition-opacity duration-300", stale && "opacity-60", className)}
    >
      <figcaption className="grid gap-0.5">
        <div className="flex min-h-7 items-center justify-between gap-3">
          <h3 className="text-sm font-medium">{title}</h3>
          {tabular && <TableToggle title={title} on={asTable} onChange={setAsTable} />}
        </div>
        <p className="text-muted-foreground text-xs leading-snug">{why}</p>
      </figcaption>
      <ErrorText>{error}</ErrorText>
      {!data ? (
        !error && <div className="bg-muted/60 h-32 animate-pulse rounded-xl" />
      ) : blank ? (
        <Hollow>{blank}</Hollow>
      ) : asTable && tabular ? (
        <div className="max-h-80 overflow-auto">{tabular}</div>
      ) : (
        <div className="grid min-w-0 gap-3">{children(data)}</div>
      )}
      {data && data.synthetic_share > 0 && (
        <div className="mt-auto flex pt-1">
          <SyntheticBadge share={data.synthetic_share} />
        </div>
      )}
    </figure>
  );
}
