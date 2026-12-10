import { createContext, useContext } from "react";
import { compact, duration, percent } from "@/components/insights/format";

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
  hero: { hours_saved: number; money_saved: number; deflection_rate: number | null; time_to_access_seconds: number | null };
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

const DOLLARS = new Intl.NumberFormat("en", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const DOLLARS_SHORT = new Intl.NumberFormat("en", { style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 1 });

export function money(value: number): string {
  return Math.abs(value) >= 10000 ? DOLLARS_SHORT.format(value) : DOLLARS.format(value);
}

export function hours(value: number): string {
  return `${Math.abs(value) >= 100 ? compact(value) : value.toFixed(1)} h`;
}

export function shown(value: number | null, unit: Unit): string {
  if (value == null) return "–";
  if (unit === "percent") return percent(value);
  if (unit === "seconds") return duration(value);
  if (unit === "hours") return hours(value);
  if (unit === "number") return value.toFixed(1);
  return compact(value);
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

function factor(ratio: number): string {
  return ratio < 10 ? ratio.toFixed(1) : compact(ratio);
}

export function shift({ unit, better, before, after }: Metric): { text: string; good: boolean | null } | null {
  if (before == null || after == null) return null;
  const good = after === before ? null : better === "up" ? after > before : after < before;
  if (unit === "percent") {
    const points = Math.round((after - before) * 100);
    return { text: `${points > 0 ? "+" : points < 0 ? "−" : "±"}${Math.abs(points)} pts`, good };
  }
  if (unit === "count" || unit === "number") {
    const diff = after - before;
    const size = unit === "count" ? compact(Math.abs(diff)) : Math.abs(diff).toFixed(1);
    return { text: `${diff > 0 ? "+" : diff < 0 ? "−" : "±"}${size}`, good };
  }
  if (!before) return after ? { text: "new", good } : null;
  const larger = Math.max(before, after) / Math.max(Math.min(before, after), 1e-9);
  const words = unit === "seconds" ? (after < before ? "faster" : "slower") : after > before ? "more" : "less";
  if (larger >= 2 && after > 0) return { text: `${factor(larger)}× ${words}`, good };
  return { text: `${Math.round((Math.abs(after - before) / before) * 100)}% ${words}`, good };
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
