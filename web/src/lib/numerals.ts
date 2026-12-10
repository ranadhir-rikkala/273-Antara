export type Kind = "count" | "money" | "duration" | "latency" | "percent" | "hours" | "decimal" | "factor";
export type Better = "up" | "down" | "neither";
export type Tone = "good" | "warn" | "bad" | "neutral";
export type Trend = "up" | "down" | "flat";
export type Verdict = "better" | "worse" | "no change" | "changed";
export type Parts = { sign: string; prefix: string; value: string; unit: string };
export type Change = { trend: Trend; tone: Tone; text: string; verdict: Verdict };
export type Deadline = { state: "breached" | "soon" | "on-track" | "none"; tone: Tone; label: string };

export const MINUS = "−";
export const DASH = "–";

const COMPACT = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const WHOLE = new Intl.NumberFormat("en", { maximumFractionDigits: 0 });
const CENTS = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const COMPACT_FROM = 10_000;
const MINUTE = 60;
const HOUR = 3600;
const DAY = 86400;
const FROM_NOTHING = 100;
const NEW_AFTER = 10;
const NEAR_ZERO = 1;
const LONG_DECIMAL = /(\d+\.\d{3,})(?:\s?(ms|s)\b)?/g;

function measured(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function counted(size: number): string {
  return size >= COMPACT_FROM ? COMPACT.format(size) : WHOLE.format(Math.round(size));
}

function money(size: number): string {
  if (size >= COMPACT_FROM) return COMPACT.format(size);
  return size < 100 && !Number.isInteger(size) ? CENTS.format(size) : WHOLE.format(Math.round(size));
}

function tidy(amount: number): string {
  if (amount >= 10) return WHOLE.format(Math.round(amount));
  const rounded = Math.round(amount * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

function spoken(seconds: number): [string, string] {
  if (seconds < 90) return [String(Math.round(seconds)), "s"];
  if (seconds < 90 * MINUTE) return [String(Math.round(seconds / MINUTE)), "min"];
  if (seconds < 2 * DAY) return [tidy(seconds / HOUR), "h"];
  return [tidy(seconds / DAY), "d"];
}

function share(ratio: number): string {
  const points = ratio * 100;
  return points > 0 && points < 1 ? "<1" : String(Math.round(points));
}

export function parts(value: number | null | undefined, kind: Kind): Parts | null {
  if (!measured(value)) return null;
  const size = Math.abs(value);
  const sign = value < 0 && size > 0 ? MINUS : "";
  const bare = { sign, prefix: "", unit: "" };
  if (kind === "money") return { ...bare, prefix: "$", value: money(size) };
  if (kind === "duration") {
    const [figure, unit] = spoken(size);
    return { ...bare, value: figure, unit };
  }
  if (kind === "latency") return size < 1000 ? { ...bare, value: String(Math.round(size)), unit: "ms" } : { ...bare, value: (size / 1000).toFixed(1), unit: "s" };
  if (kind === "percent") return { ...bare, value: share(size), unit: "%" };
  if (kind === "hours") return { ...bare, value: size >= 100 ? counted(size) : size.toFixed(1), unit: "h" };
  if (kind === "decimal") return { ...bare, value: size.toFixed(1) };
  if (kind === "factor") return { ...bare, value: size < 10 ? size.toFixed(1) : counted(size), unit: "×" };
  return { ...bare, value: counted(size) };
}

export function joined(found: Parts): string {
  const gap = found.unit && found.unit !== "%" && found.unit !== "×" ? " " : "";
  return `${found.sign}${found.prefix}${found.value}${gap}${found.unit}`;
}

export function format(value: number | null | undefined, kind: Kind): string {
  const found = parts(value, kind);
  return found ? joined(found) : DASH;
}

function judged(trend: Trend, better: Better): Pick<Change, "tone" | "verdict"> {
  if (trend === "flat") return { tone: "neutral", verdict: "no change" };
  if (better === "neither") return { tone: "neutral", verdict: "changed" };
  return trend === better ? { tone: "good", verdict: "better" } : { tone: "bad", verdict: "worse" };
}

function signed(amount: number): string {
  return amount > 0 ? "+" : amount < 0 ? MINUS : "±";
}

function moved(trend: Trend, better: Better, text: string): Change {
  return { trend, text, ...judged(trend, better) };
}

export function difference(
  before: number | null | undefined,
  after: number | null | undefined,
  kind: Kind,
  better: Better,
): Change | null {
  if (!measured(before) || !measured(after)) return null;
  const trend: Trend = after > before ? "up" : after < before ? "down" : "flat";
  if (kind === "percent") {
    const points = Math.round((after - before) * 100);
    return moved(points ? trend : "flat", better, `${signed(points)}${Math.abs(points)} pts`);
  }
  if (kind === "count" || kind === "decimal") {
    const amount = after - before;
    const size = kind === "count" ? counted(Math.abs(amount)) : Math.abs(amount).toFixed(1);
    return moved(trend, better, `${signed(amount)}${size}`);
  }
  if (!before) return after ? moved(trend, better, "new") : null;
  const words = kind === "duration" ? (after < before ? "faster" : "slower") : after > before ? "more" : "less";
  const larger = Math.max(before, after) / Math.max(Math.min(before, after), 1e-9);
  if (larger >= FROM_NOTHING && after > before) return moved(trend, better, "new");
  if (larger >= FROM_NOTHING && after > 0) return moved(trend, better, `>${FROM_NOTHING}× ${words}`);
  if (larger >= 2 && after > 0) return moved(trend, better, `${larger < 10 ? larger.toFixed(1) : counted(larger)}× ${words}`);
  return moved(trend, better, `${Math.round((Math.abs(after - before) / before) * 100)}% ${words}`);
}

function secondsSince(at: string | number | Date, now: number): number {
  return (now - new Date(at).getTime()) / 1000;
}

export function ago(at: string | number | Date, now = Date.now()): string {
  const seconds = secondsSince(at, now);
  if (!measured(seconds)) return DASH;
  if (Math.abs(seconds) < 45) return "just now";
  return seconds < 0 ? `in ${format(-seconds, "duration")}` : `${format(seconds, "duration")} ago`;
}

export function elapsed(at: string | number | Date, now = Date.now()): string {
  const seconds = secondsSince(at, now);
  return measured(seconds) ? format(Math.max(0, seconds), "duration") : DASH;
}

export function relative(ratio: number | null | undefined, better: Better, before?: number | null): Change | null {
  if (!measured(ratio)) return null;
  const rounded = Math.round(ratio * 100);
  const trend: Trend = rounded > 0 ? "up" : rounded < 0 ? "down" : "flat";
  if (ratio >= NEW_AFTER && measured(before) && before >= NEAR_ZERO) return moved(trend, better, `${counted(ratio + 1)}× more`);
  if (ratio >= NEW_AFTER) return moved(trend, better, "new");
  return moved(trend, better, `${signed(rounded)}${Math.abs(rounded)}%`);
}

export function level(value: number | null | undefined, { warn, bad, better = "down" }: { warn: number; bad: number; better?: "up" | "down" }): Tone {
  if (!measured(value)) return "neutral";
  if (better === "down") return value >= bad ? "bad" : value >= warn ? "warn" : "good";
  return value <= bad ? "bad" : value <= warn ? "warn" : "good";
}

const RISKS: Record<string, { tone: Tone; label: string; rank: number }> = {
  high: { tone: "bad", label: "High risk", rank: 3 },
  medium: { tone: "warn", label: "Medium risk", rank: 2 },
  low: { tone: "good", label: "Low risk", rank: 1 },
};

export function risk(value: string | null | undefined): { tone: Tone; label: string; rank: number } {
  return RISKS[(value || "").toLowerCase()] ?? { tone: "neutral", label: "Risk not set", rank: 0 };
}

export function remaining(seconds: number | null | undefined, warnWithin = HOUR): Deadline {
  if (!measured(seconds)) return { state: "none", tone: "neutral", label: "No deadline" };
  if (seconds < 0) return { state: "breached", tone: "bad", label: "Past due" };
  if (seconds < warnWithin) return { state: "soon", tone: "warn", label: "Due soon" };
  return { state: "on-track", tone: "good", label: "On track" };
}

export function tidyText(text: string): string {
  return text.replace(LONG_DECIMAL, (_match, figure: string, unit?: string) => {
    const value = Number(figure);
    if (unit === "s") return format(value, "duration");
    if (unit === "ms") return format(value, "latency");
    return format(value, value >= 10 ? "count" : "decimal");
  });
}

function spanDays(range: { start: string; end: string }): number {
  return Math.round((Date.parse(range.end) - Date.parse(range.start)) / 86400000);
}

export function periodHeads(before: { start: string; end: string }, after: { start: string; end: string }): [string, string] {
  const first = spanDays(before);
  const last = spanDays(after);
  const weeks = first % 7 === 0 ? (first === 7 ? "week" : `${first / 7} weeks`) : first === 1 ? "day" : `${first} days`;
  return [`First ${weeks}`, last === 1 ? "Last day" : `Last ${last} days`];
}
