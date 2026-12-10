export type Ask = {
  kind: "joiner" | "mover" | "leaver";
  user_id: string;
  display_name: string;
  title: string;
  department: string;
  manager_id: string;
  group: string;
  reason: string;
  start_date: string;
  end_date: string;
  effective_date: string;
};

export function todayUtc(now: Date = new Date()) {
  return now.toISOString().slice(0, 10);
}

export function moment(iso: string) {
  const stamp = new Date(iso);
  const day = stamp.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  const time = stamp.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "UTC" });
  return `${day}, ${time} UTC`;
}

export function missing(ask: Ask): string | null {
  if (ask.reason.trim().length < 10) return "Give a reason of at least a few words";
  if (ask.kind === "joiner") {
    if (!ask.display_name.trim() || !ask.user_id.trim()) return "Give a name and a user id";
    if (!ask.department) return "Choose a department";
    if (!ask.manager_id) return "Choose a manager";
    if (ask.group === "contractors" && !ask.end_date) return "Choose the contract's end date";
    if (ask.end_date && ask.start_date && ask.end_date < ask.start_date) return "The end date must come after the start date";
  }
  return null;
}
