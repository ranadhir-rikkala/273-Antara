import type { ComponentType, ReactNode } from "react";
import { Num } from "@/components/num";
import { cn } from "@/lib/utils";

// Shared page chrome. Pages sit on the paper sheet; the title leads, everything else stays quiet so content leads.

export function Page({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("mx-auto w-full max-w-5xl px-5 pt-6 pb-16 md:px-10 md:pt-10", className)}>{children}</div>;
}

export function PageHeader({ title, eyebrow, children }: { title: string; eyebrow?: string; children?: ReactNode }) {
  return (
    <header className="mb-7 flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
      <div className="grid gap-1">
        {eyebrow && <p className="text-faint text-[11px] font-medium tracking-[0.12em] uppercase">{eyebrow}</p>}
        <h1 className="font-display text-[2rem] leading-[1.1] font-[560] tracking-[-0.015em]">{title}</h1>
      </div>
      {children && <div className="flex items-center gap-2">{children}</div>}
    </header>
  );
}

export type Tone = "good" | "bad" | "warn" | "";

const DOT: Record<Tone, string> = { good: "bg-signal", bad: "bg-destructive", warn: "bg-waiting", "": "bg-faint" };
const CHIP: Record<Tone, string> = {
  good: "bg-signal/[0.08] text-signal border-signal/20",
  bad: "bg-destructive/[0.08] text-destructive border-destructive/25",
  warn: "bg-waiting/[0.09] text-waiting border-waiting/25",
  "": "bg-muted text-muted-foreground border-border",
};

/** A status in words on a tint whose colour carries the meaning: jade is fine, saffron waits, vermilion is risk. */
export function StatusBadge({ tone, children, className }: { tone: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cn("chip inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium whitespace-nowrap", CHIP[tone], className)}>
      <i className={cn("size-1.5 rounded-full", DOT[tone])} aria-hidden />
      {children}
    </span>
  );
}

export function Filter<T extends string>({ value, onChange, options }: { value: T; onChange: (value: T) => void; options: [T, string][] }) {
  return (
    <div role="group" aria-label="Show" className="bg-muted flex items-center gap-0.5 rounded-full p-0.5 shadow-[inset_0_0_0_1px_var(--border)]">
      {options.map(([key, label]) => (
        <button
          key={key}
          type="button"
          aria-pressed={value === key}
          onClick={() => onChange(key)}
          className={cn(
            "text-muted-foreground hover:text-foreground h-7 rounded-full px-3 text-xs font-medium transition-[color,background-color,box-shadow]",
            value === key && "bg-card text-foreground shadow-raised",
          )}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

export function Hint({ id, children, className }: { id?: string; children: ReactNode; className?: string }) {
  if (!children) return null;
  return (
    <p id={id} className={cn("text-muted-foreground text-xs", className)}>
      {children}
    </p>
  );
}

export function ErrorText({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="text-destructive text-sm">
      {children}
    </p>
  );
}

/** A quiet list: rows on one raised sheet, divided by hairlines, instead of a pile of cards. */
export function List({ children, className }: { children: ReactNode; className?: string }) {
  return <ul className={cn("bg-card divide-y overflow-hidden rounded-2xl border", className)}>{children}</ul>;
}

export function Empty({ title, children, icon: Icon }: { title: string; children?: ReactNode; icon?: ComponentType<{ className?: string }> }) {
  return (
    <div className="bg-card/50 flex flex-col items-center gap-1.5 rounded-2xl border border-dashed px-6 py-14 text-center">
      {Icon && (
        <span className="bg-accent text-primary mb-2 flex size-10 items-center justify-center rounded-xl">
          <Icon className="size-5" />
        </span>
      )}
      <p className="font-medium">{title}</p>
      {children && <p className="text-muted-foreground max-w-sm text-sm">{children}</p>}
    </div>
  );
}

/** Headline numbers on one strip, split by hairlines, so they read as one summary rather than four boxes. */
export function MetricStrip({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("bg-border mb-8 grid grid-cols-2 gap-px overflow-hidden rounded-2xl border md:grid-cols-4", className)}>{children}</div>;
}

export function Metric({ icon: Icon, label, value, hint, tone = "" }: { icon?: ComponentType<{ className?: string }>; label: string; value: ReactNode; hint?: ReactNode; tone?: Tone }) {
  return (
    <div className="bg-card grid content-start gap-1 px-5 py-4">
      <div className="text-muted-foreground flex items-center gap-1.5 text-xs font-medium">
        {Icon && <Icon className={cn("size-3.5", tone === "warn" ? "text-waiting" : tone === "bad" ? "text-destructive" : tone === "good" ? "text-signal" : "text-primary")} />}
        {label}
      </div>
      <div className="num-scope text-[1.75rem] leading-tight font-semibold tracking-tight tabular-nums" data-tone={tone || undefined}>
        {typeof value === "number" ? <Num value={value} /> : value}
      </div>
      {hint && <div className="text-faint text-xs">{hint}</div>}
    </div>
  );
}
