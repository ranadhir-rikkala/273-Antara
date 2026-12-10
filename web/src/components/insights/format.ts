import { format } from "@/lib/numerals";

export function compact(value: number): string {
  return format(value, "count");
}

export function percent(value: number | null | undefined): string {
  return format(value, "percent");
}

export function duration(seconds: number | null | undefined): string {
  return format(seconds == null ? seconds : Math.abs(seconds), "duration");
}

export function ago(iso: string): string {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  return seconds < 45 ? "just now" : `${duration(seconds)} ago`;
}

export function relative(iso: string): string {
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  if (Math.abs(seconds) < 45) return "now";
  return seconds > 0 ? `in ${duration(seconds)}` : `${duration(seconds)} ago`;
}

export function until(iso: string): string {
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  return seconds <= 0 ? `${duration(-seconds)} late` : `in ${duration(seconds)}`;
}

const HOUR = new Intl.DateTimeFormat("en", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const WEEKDAY_HOUR = new Intl.DateTimeFormat("en", { weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const DAY = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });
const LONG = new Intl.DateTimeFormat("en", { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const LONG_DAY = new Intl.DateTimeFormat("en", { weekday: "short", month: "short", day: "numeric" });

export function tick(iso: string, range: string): string {
  const at = new Date(iso);
  if (range === "24h") return HOUR.format(at);
  if (range === "7d") return WEEKDAY_HOUR.format(at);
  return DAY.format(at);
}

export function period(iso: string, range: string): string {
  const at = new Date(iso);
  if (range === "30d") return LONG_DAY.format(at);
  const span = range === "24h" ? 3600000 : 21600000;
  return `${LONG.format(at)}–${HOUR.format(new Date(at.getTime() + span))}`;
}

export function stamp(iso: string): string {
  return LONG.format(new Date(iso));
}
