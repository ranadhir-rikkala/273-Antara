import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

// Shared page chrome. Pages sit inside the inset panel; everything here stays quiet so content leads.

export function Page({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("mx-auto w-full max-w-5xl px-5 pt-10 pb-16 md:px-10", className)}>{children}</div>;
}

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="mb-7 flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
      <h1 className="text-[1.65rem] font-semibold tracking-tight">{title}</h1>
      {children && <div className="flex items-center gap-2">{children}</div>}
    </header>
  );
}

export type Tone = "good" | "bad" | "warn" | "";

const DOT: Record<Tone, string> = { good: "bg-signal", bad: "bg-destructive", warn: "bg-waiting", "": "bg-faint" };

/** A status in words, with a small dot whose colour carries the meaning. */
export function StatusBadge({ tone, children, className }: { tone: Tone; children: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "chip text-muted-foreground inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs whitespace-nowrap",
        tone === "bad" && "text-destructive border-destructive/30",
        className,
      )}
    >
      <i className={cn("size-1.5 rounded-full", DOT[tone])} aria-hidden />
      {children}
    </span>
  );
}

export function Filter<T extends string>({ value, onChange, options }: { value: T; onChange: (value: T) => void; options: [T, string][] }) {
  return (
    <div role="group" aria-label="Show" className="bg-card flex items-center gap-0.5 rounded-full border p-0.5">
      {options.map(([key, label]) => (
        <button
          key={key}
          type="button"
          aria-pressed={value === key}
          onClick={() => onChange(key)}
          className={cn(
            "text-muted-foreground hover:text-foreground h-7 rounded-full px-3 text-xs font-medium transition-colors",
            value === key && "bg-accent text-foreground",
          )}
        >
          {label}
        </button>
      ))}
    </div>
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

/** A quiet list: rows on one raised surface, divided by hairlines, instead of a pile of cards. */
export function List({ children, className }: { children: ReactNode; className?: string }) {
  return <ul className={cn("bg-card/60 divide-y overflow-hidden rounded-2xl border", className)}>{children}</ul>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-1.5 rounded-2xl border border-dashed px-6 py-14 text-center">
      <p className="font-medium">{title}</p>
      {children && <p className="text-muted-foreground max-w-sm text-sm">{children}</p>}
    </div>
  );
}
