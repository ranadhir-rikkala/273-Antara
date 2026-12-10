const HOUR = 3600;
const DAY = 86400;
export const LEASE_STEPS = [HOUR, DAY, 7 * DAY, 30 * DAY];
const GROUPS: Record<string, string> = { "security-leads": "Security leads", managers: "Managers" };
const OUTCOMES: Record<string, string> = { approved: "Approved", denied: "Denied", expired: "Expired", escalated: "Escalated", withdrawn: "Withdrawn" };

export type HeldStep = {
  approver_id?: string | null;
  approver_group?: string | null;
  approver_name?: string | null;
  escalation_level?: number;
  escalated_to?: string | null;
  escalated_to_name?: string | null;
};

export type Peers = { department: string; size: number; read: number; write: number };

export function leaseChoices(asked: number | null | undefined, offered?: number[] | null): number[] {
  if (!asked || asked < HOUR) return [];
  if (offered?.length) return offered;
  return [...new Set([...LEASE_STEPS.filter((seconds) => seconds < asked), asked])];
}

function spoken(seconds: number): string {
  if (seconds % DAY === 0) return `${seconds / DAY} ${seconds === DAY ? "day" : "days"}`;
  const hours = Math.round(seconds / HOUR);
  return `${hours} ${hours === 1 ? "hour" : "hours"}`;
}

export function leaseOption(seconds: number, lasts: number | null | undefined, requested: number | null | undefined): string {
  if (seconds !== lasts) return `for ${spoken(seconds)}`;
  return `for ${spoken(seconds)} (${requested ? "as asked" : "no duration given"})`;
}

export function leaseAsked(lasts: number, requested: number | null | undefined): string {
  return requested ? `Asked for ${spoken(lasts)}` : `No duration given · up to ${spoken(lasts)}`;
}

export function leaseBody(seconds: number): { days: number } | { hours: number } {
  return seconds % DAY === 0 ? { days: seconds / DAY } : { hours: Math.round(seconds / HOUR) };
}

export function holderNow(step: HeldStep): string {
  const level = step.escalation_level || 0;
  if (level >= 2) return "the security leads";
  if (level === 1 && step.escalated_to) return step.escalated_to_name || step.escalated_to;
  if (step.approver_id) return step.approver_name || step.approver_id;
  return GROUPS[step.approver_group || ""] || step.approver_group || "Approvers";
}

export function stepPerson(step: HeldStep & { status: string; decided_by?: string | null; decided_by_name?: string | null }): string {
  const decided = step.status === "APPROVED" || step.status === "DENIED";
  if (decided && step.decided_by) return step.decided_by_name || step.decided_by;
  return holderNow(step);
}

export function noticeOutcome(notice: { outcome?: string | null }): string | null {
  return notice.outcome ? OUTCOMES[notice.outcome] || null : null;
}

export function noticeFoot(notice: { outcome?: string | null; outcome_detail?: string | null }): string {
  if (!notice.outcome) return "";
  if (notice.outcome === "escalated") return `escalated to ${notice.outcome_detail || "someone else"}, nothing left for you to do`;
  if (notice.outcome_detail) return `${notice.outcome} by ${notice.outcome_detail}`;
  return `${notice.outcome}, nothing left to do`;
}

export function peerLine(peers: Peers | null | undefined, role: string): string | null {
  if (!peers) return null;
  if (!peers.size) return `Nobody else in ${peers.department}`;
  const held = role === "write" ? peers.write : peers.read;
  const where = `in ${peers.department}`;
  if (peers.size === 1) return `The one other person ${where} ${held ? "holds" : "does not hold"} ${role}`;
  if (!held) return `None of the ${peers.size} others ${where} hold ${role}`;
  if (held >= peers.size) return `All ${peers.size} others ${where} hold ${role}`;
  return `${held} of ${peers.size} others ${where} ${held === 1 ? "holds" : "hold"} ${role}`;
}

export function slaHours(seconds: number): string {
  if (seconds < HOUR) return `${Math.round(seconds / 60)} min`;
  return `${Math.round((seconds / HOUR) * 10) / 10} h`;
}

export function askLine(name: string, role: string, target: string): string {
  return `${name} wants ${role} access to ${target}`;
}

export function approvalCounts(items: { risk?: string | null; escalated?: boolean }[]): { high: number; escalated: number; routine: number } {
  const high = items.filter((item) => (item.risk || "").toLowerCase() === "high").length;
  return { high, escalated: items.filter((item) => item.escalated).length, routine: items.length - high };
}
