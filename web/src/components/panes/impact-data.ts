import { createContext, useContext } from "react";
import { difference, format, type Change, type Kind } from "@/lib/numerals";

export type ImpactWindow = "30d" | "90d";
export type Unit = "percent" | "seconds" | "count" | "number" | "hours";
export type Spread = { median: number | null; p90: number | null; count: number };
export type Series = { buckets: string[]; series: { key: string; values: (number | null)[] }[] };
export type Span = { start: string; end: string };

export type Impact = {
  window: ImpactWindow;
  generated_at: string;
  assumptions: { minutes_per_ticket: number; minutes_per_approval: number; minutes_per_provision: number; hourly_cost: number; approval_sla_hours: number };
  synthetic_share: number;
  period: Span;
  hero: { hours_saved: number; money_saved: number; deflection_rate: number | null; time_to_access_seconds: number | null; period: Span };
  savings: {
    tickets_avoided: number; auto_approvals: number; access_provisioned: number;
    hours: { tickets: number; approvals: number; provisioning: number }; hours_total: number; money: number;
  };
  resolution: {
    questions: number; answered: number; ai_resolved: number; handoffs: number; deflection_rate: number | null;
    tickets: { opened: number; resolved: number; handoffs_resolved: number; resolve_seconds: Spread };
  };
  access: {
    requests: number; auto_approved: number; human_approved: number; denied: number; expired: number; granted: number; auto_removed: number;
    auto_approval_rate: number | null; within_sla_rate: number | null; time_to_access_seconds: Spread;
    by_policy: { key: string; risk: string; role: string; requests: number; auto: number; rate: number | null }[];
  };
  adoption: { people: number; weekly_active: number; adoption_rate: number | null; active_people: number; questions_per_active_user: number | null };
  hygiene: {
    issued: number; time_boxed_share: number | null; standing_privileged_start: number; standing_privileged_end: number;
    auto_removed: number; removed_early: number; mean_lifetime_seconds: number | null;
  };
  funnels: { resolution: { key: string; count: number }[]; access: { key: string; count: number }[] };
  before_after: { before: Span; after: Span; metrics: { key: string; unit: Unit; better: "up" | "down"; before: number | null; after: number | null }[] };
  topics: { key: string; count: number; tickets: number }[];
  trends: { step: "day" | "week"; rates: Series; time_to_access: Series; hours: Series; questions: Series; active: Series };
};

export type Settings = { window: ImpactWindow; minutesPerTicket: number; hourlyCost: number; headcount: number | null };

export const IMPACT_GROUPS = ["managers", "security-leads", "operators", "executives", "auditors"];
export const WINDOWS: [ImpactWindow, string][] = [["30d", "30 days"], ["90d", "90 days"]];
export const DAYS: Record<ImpactWindow, number> = { "30d": 30, "90d": 91 };
export const DEFAULTS: Settings = { window: "90d", minutesPerTicket: 18, hourlyCost: 65, headcount: null };
export const LIMITS = { minutesPerTicket: [0, 480], hourlyCost: [0, 1000], headcount: [1, 100000] } as const;
const STORED = "antara.impact";
export const REFRESH_TICKS = 6;

function within(value: unknown, [low, high]: readonly [number, number]): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= low && value <= high ? value : null;
}

export function load(): Settings {
  try {
    const saved = JSON.parse(localStorage.getItem(STORED) || "{}");
    return {
      window: WINDOWS.some(([key]) => key === saved.window) ? saved.window : DEFAULTS.window,
      minutesPerTicket: within(saved.minutesPerTicket, LIMITS.minutesPerTicket) ?? DEFAULTS.minutesPerTicket,
      hourlyCost: within(saved.hourlyCost, LIMITS.hourlyCost) ?? DEFAULTS.hourlyCost,
      headcount: within(saved.headcount, LIMITS.headcount),
    };
  } catch {
    return DEFAULTS;
  }
}

export function save(settings: Settings) {
  try {
    localStorage.setItem(STORED, JSON.stringify(settings));
  } catch {
    /* private mode */
  }
}

export const KINDS: Record<Unit, Kind> = { percent: "percent", seconds: "duration", count: "count", number: "decimal", hours: "hours" };

export function money(value: number): string {
  return format(value, "money");
}

export function hours(value: number): string {
  return format(value, "hours");
}

export function shown(value: number | null, unit: Unit): string {
  return format(value, KINDS[unit]);
}

export function span(range: Span): string {
  const day = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });
  return `${day.format(new Date(range.start))} – ${day.format(new Date(new Date(range.end).getTime() - 1))}`;
}

export function windowName(data: Impact): string {
  return data.window === "90d" ? "last 13 weeks" : `last ${DAYS[data.window]} days`;
}

export type Metric = Impact["before_after"]["metrics"][number];

export function metric(data: Impact, key: string): Metric | undefined {
  return data.before_after.metrics.find((item) => item.key === key);
}

export function shift({ unit, better, before, after }: Metric): Change | null {
  return difference(before, after, KINDS[unit], better);
}

export type Source = {
  data: Impact | null;
  stale: boolean;
  error: string | null;
  settings: Settings;
  update: (patch: Partial<Settings>) => void;
};

export const ImpactContext = createContext<Source | null>(null);

export function useImpact(): Source {
  const source = useContext(ImpactContext);
  if (!source) throw new Error("useImpact needs an ImpactProvider");
  return source;
}
