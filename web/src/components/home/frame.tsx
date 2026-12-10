import { ArrowRightIcon } from "lucide-react";
import type { ReactNode } from "react";
import { StatusIcon, type Tone } from "@/components/num";
import { cn } from "@/lib/utils";

const INSIGHTS_TAB = "antara.insights.tab";
const INSIGHTS_WINDOW = "antara.insights.window";

export function openInsights(tab: string, window?: string) {
  try {
    sessionStorage.setItem(INSIGHTS_TAB, tab);
    if (window) sessionStorage.setItem(INSIGHTS_WINDOW, window);
  } catch {
    return void (location.hash = "insights");
  }
  location.hash = "insights";
}

export type Link = { label: string; href?: string; insights?: [string, string?] };

function Go({ link }: { link: Link }) {
  const className = "text-primary hover:bg-accent inline-flex h-7 shrink-0 items-center gap-1 rounded-full px-2.5 text-xs font-medium transition-colors";
  const body = (
    <>
      {link.label}
      <ArrowRightIcon className="size-3.5" aria-hidden />
    </>
  );
  if (link.insights) {
    const [tab, window] = link.insights;
    return <button type="button" className={className} onClick={() => openInsights(tab, window)}>{body}</button>;
  }
  return <a href={link.href} className={className}>{body}</a>;
}

export function Strip({ children }: { children: ReactNode }) {
  return <div className="bg-border flex flex-wrap gap-px overflow-hidden rounded-2xl border">{children}</div>;
}

export function Kpi({ label, value, foot, tone }: { label: string; value: ReactNode; foot?: ReactNode; tone?: Tone }) {
  return (
    <div className="bg-card grid min-w-0 grow basis-[10.5rem] content-start gap-1.5 px-4 pt-3.5 pb-3">
      <div className="text-muted-foreground flex items-center gap-1.5 truncate text-[11px] font-medium tracking-[0.06em] uppercase">
        {tone && tone !== "neutral" && <StatusIcon tone={tone} className="size-3" />}
        {label}
      </div>
      <div className="num-scope text-[1.75rem] leading-none font-semibold tracking-tight tabular-nums" data-tone={tone && tone !== "neutral" ? tone : undefined}>
        {value}
      </div>
      {foot && <div className="text-faint min-w-0 text-[11px] leading-snug">{foot}</div>}
    </div>
  );
}

const PILL: Record<Tone, string> = {
  good: "bg-num-good/10 text-num-good",
  warn: "bg-num-warn/12 text-num-warn",
  bad: "bg-num-bad/12 text-num-bad",
  neutral: "bg-muted text-muted-foreground",
};

export function Pane({
  title, about, count, tone = "neutral", link, children, className,
}: { title: string; about?: string; count?: number; tone?: Tone; link?: Link; children: ReactNode; className?: string }) {
  return (
    <section className={cn("bg-card flex min-w-0 flex-col rounded-2xl border px-4 pt-3.5 pb-4", className)} aria-label={title}>
      <header className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-sm font-medium">
            {title}
            {count != null && <span className={cn("num rounded-full px-2 text-[11px] leading-5 font-semibold", PILL[tone])}>{count}</span>}
          </h3>
          {about && <p className="text-muted-foreground mt-0.5 text-xs leading-snug">{about}</p>}
        </div>
        {link && <Go link={link} />}
      </header>
      <div className="grid min-w-0 flex-1 content-start gap-3">{children}</div>
    </section>
  );
}

export function Band({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div className="grid gap-2.5">
      <h2 className="text-faint text-[11px] font-medium tracking-[0.12em] uppercase">{label}</h2>
      <div className={cn("grid items-start gap-4 [&>*:only-child]:col-span-full", className)}>{children}</div>
    </div>
  );
}

export function Rows({ rows }: { rows: { key: string; label: ReactNode; value: ReactNode; hint?: ReactNode }[] }) {
  return (
    <dl className="divide-y text-sm">
      {rows.map((row) => (
        <div key={row.key} className="flex items-baseline justify-between gap-4 py-2 first:pt-0 last:pb-0">
          <dt className="text-muted-foreground min-w-0">
            {row.label}
            {row.hint && <span className="text-faint block text-[11px]">{row.hint}</span>}
          </dt>
          <dd className="shrink-0 font-medium">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Loading() {
  return <div className="bg-muted/60 h-24 animate-pulse rounded-xl" aria-busy />;
}

export function Clear({ children }: { children: ReactNode }) {
  return (
    <p className="text-muted-foreground flex items-center gap-2 rounded-xl border border-dashed px-4 py-5 text-sm">
      <StatusIcon tone="good" label="All clear" className="size-4" />
      {children}
    </p>
  );
}

export function tone(condition: boolean, when: Tone = "warn", otherwise: Tone = "good"): Tone {
  return condition ? when : otherwise;
}

export function listTone(value: Tone): "good" | "warn" | "bad" | "" {
  return value === "neutral" ? "" : value;
}

export function secondsUntil(iso: string | null | undefined, now = Date.now()): number | null {
  return iso ? (new Date(iso).getTime() - now) / 1000 : null;
}

export const DAY = 86400;
export const WEEK = 7 * DAY;

export function busy(series: { values: number[] }[]): boolean {
  return series.some((line) => line.values.some((value) => value > 0));
}
