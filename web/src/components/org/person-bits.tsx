import { BriefcaseIcon, CrownIcon, HeadsetIcon, HeartHandshakeIcon, LandmarkIcon, ScaleIcon, ServerCogIcon, ShieldCheckIcon, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { ROLE_NAMES } from "@/lib/antara";
import { cn } from "@/lib/utils";
import { DEPT_VAR, departmentStyle, initials } from "./model";

type Badge = { icon: LucideIcon; className: string };

const BADGES: Record<string, Badge> = {
  executives: { icon: LandmarkIcon, className: "border-primary/25 bg-primary/[0.07] text-primary" },
  managers: { icon: CrownIcon, className: "border-primary/25 bg-primary/[0.07] text-primary" },
  "security-leads": { icon: ShieldCheckIcon, className: "border-waiting/30 bg-waiting/[0.08] text-waiting" },
  operators: { icon: ServerCogIcon, className: "border-waiting/30 bg-waiting/[0.08] text-waiting" },
  contractors: { icon: BriefcaseIcon, className: "border-dashed border-faint/60 bg-muted text-muted-foreground" },
  "service-desk": { icon: HeadsetIcon, className: "border-signal/25 bg-signal/[0.07] text-signal" },
  "people-ops": { icon: HeartHandshakeIcon, className: "border-signal/25 bg-signal/[0.07] text-signal" },
  auditors: { icon: ScaleIcon, className: "border-border bg-muted text-muted-foreground" },
};

const BADGE_ORDER = ["executives", "security-leads", "operators", "managers", "service-desk", "people-ops", "auditors", "contractors"];

export function badgeGroups(groups: string[]) {
  return BADGE_ORDER.filter((group) => groups.includes(group));
}

export function GroupBadge({ group, compact = false }: { group: string; compact?: boolean }) {
  const badge = BADGES[group];
  const label = ROLE_NAMES[group] ?? group;
  if (!badge) return <span className="border-border text-muted-foreground inline-flex h-5 items-center rounded-full border px-1.5 text-[11px]">{label}</span>;
  const Icon = badge.icon;
  return (
    <span
      className={cn("inline-flex h-5 shrink-0 items-center gap-1 rounded-full border text-[11px] font-medium whitespace-nowrap", compact ? "w-5 justify-center" : "px-1.5", badge.className)}
      title={compact ? label : undefined}
    >
      <Icon className="size-3" aria-hidden />
      {compact ? <span className="sr-only">{label}</span> : label}
    </span>
  );
}

export function Avatar({ name, department, size = "md", className }: { name: string; department: string; size?: "sm" | "md" | "lg"; className?: string }) {
  return (
    <span
      className={cn(
        DEPT_VAR,
        "flex shrink-0 items-center justify-center rounded-full font-semibold tracking-[0.02em] tabular-nums",
        size === "sm" && "size-7 text-[11px]",
        size === "md" && "size-10 text-[13px]",
        size === "lg" && "size-14 text-lg",
        className,
      )}
      style={{
        ...departmentStyle(department),
        background: "color-mix(in oklab, var(--dept) 15%, var(--card))",
        color: "color-mix(in oklab, var(--dept) 78%, var(--foreground))",
        boxShadow: "inset 0 0 0 1px color-mix(in oklab, var(--dept) 22%, transparent)",
      }}
      aria-hidden
    >
      {initials(name)}
    </span>
  );
}

export function DepartmentChip({ department, className, children }: { department: string; className?: string; children?: ReactNode }) {
  return (
    <span
      className={cn(DEPT_VAR, "inline-flex h-5 max-w-full min-w-0 items-center gap-1.5 rounded-full px-2 text-[11px] font-medium", className)}
      style={{
        ...departmentStyle(department),
        background: "color-mix(in oklab, var(--dept) 10%, transparent)",
        color: "color-mix(in oklab, var(--dept) 82%, var(--foreground))",
      }}
    >
      <i className="size-1.5 shrink-0 rounded-full bg-(--dept)" aria-hidden />
      <span className="truncate">{department || "No department"}</span>
      {children !== undefined && <span className="tabular-nums opacity-70">{children}</span>}
    </span>
  );
}
