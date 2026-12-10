import { ArrowDownRightIcon, ArrowUpRightIcon, CircleCheckIcon, CircleDashedIcon, Clock3Icon, MinusIcon, SignalHighIcon, SignalLowIcon, SignalMediumIcon, TriangleAlertIcon, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { DASH, parts, remaining, risk, type Change, type Kind, type Tone } from "@/lib/numerals";
import { cn } from "@/lib/utils";

export type { Change, Kind, Tone } from "@/lib/numerals";

export function Num({ value, kind = "count", tone, plain = false, className }: { value: number | null | undefined; kind?: Kind; tone?: Tone; plain?: boolean; className?: string }) {
  const found = parts(value, kind);
  if (!found) return <span className={cn("num num-empty", className)}>{DASH}</span>;
  return (
    <span className={cn("num", className)} data-kind={kind} data-tone={tone && tone !== "neutral" ? tone : undefined} data-plain={plain || undefined}>
      {found.sign}
      {found.prefix && <span className="num-unit" data-at="start">{found.prefix}</span>}
      {found.value}
      {found.unit && <span className="num-unit" data-at="end">{found.unit}</span>}
    </span>
  );
}

const TONE_TEXT: Record<Tone, string> = { good: "text-num-good", warn: "text-num-warn", bad: "text-num-bad", neutral: "text-muted-foreground" };
const TONE_ICON: Record<Tone, LucideIcon> = { good: CircleCheckIcon, warn: Clock3Icon, bad: TriangleAlertIcon, neutral: CircleDashedIcon };
const TONE_WORD: Record<Tone, string> = { good: "Fine", warn: "Needs a look", bad: "Urgent", neutral: "No verdict" };

export function toneText(tone: Tone): string {
  return TONE_TEXT[tone];
}

export function StatusIcon({ tone, className, label }: { tone: Tone; className?: string; label?: string }) {
  const Icon = TONE_ICON[tone];
  return <Icon className={cn("size-3.5 shrink-0", TONE_TEXT[tone], className)} role="img" aria-label={label ?? TONE_WORD[tone]} />;
}

const TREND_ICON: Record<Change["trend"], LucideIcon> = { up: ArrowUpRightIcon, down: ArrowDownRightIcon, flat: MinusIcon };

export function Delta({ change, className, children }: { change: Change | null | undefined; className?: string; children?: ReactNode }) {
  if (!change) return null;
  const Icon = TREND_ICON[change.trend];
  return (
    <span className={cn("num inline-flex items-center gap-0.5 text-xs font-medium whitespace-nowrap", TONE_TEXT[change.tone], className)}>
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {change.text}
      <span className="sr-only">({change.verdict})</span>
      {children}
    </span>
  );
}

const RISK_ICON: Record<number, LucideIcon> = { 3: SignalHighIcon, 2: SignalMediumIcon, 1: SignalLowIcon, 0: CircleDashedIcon };

export function RiskMark({ level, className, short = false }: { level: string | null | undefined; className?: string; short?: boolean }) {
  const found = risk(level);
  const Icon = RISK_ICON[found.rank];
  return (
    <span className={cn("inline-flex items-center gap-1 text-xs font-medium whitespace-nowrap", TONE_TEXT[found.tone], className)}>
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {short ? found.label.replace(" risk", "") : found.label}
    </span>
  );
}

export function TimeLeft({ seconds, warnWithin, className, late = "late" }: { seconds: number | null | undefined; warnWithin?: number; className?: string; late?: string }) {
  const deadline = remaining(seconds, warnWithin);
  if (deadline.state === "none") return <span className={cn("num num-empty", className)}>{DASH}</span>;
  return (
    <span className={cn("inline-flex items-center gap-1 text-xs whitespace-nowrap", className)}>
      <StatusIcon tone={deadline.tone} label={deadline.label} />
      <Num value={Math.abs(seconds as number)} kind="duration" tone={deadline.tone} />
      <span className="text-muted-foreground">{deadline.state === "breached" ? late : "left"}</span>
    </span>
  );
}
