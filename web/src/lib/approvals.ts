const HOUR = 3600;
const DAY = 86400;
const SHORTER = [HOUR, DAY, 7 * DAY, 14 * DAY];
const GROUPS: Record<string, string> = { "security-leads": "Security leads", managers: "Managers" };
const OUTCOMES: Record<string, string> = { approved: "Approved", denied: "Denied", expired: "Expired" };

export type HeldStep = {
  approver_id?: string | null;
  approver_group?: string | null;
  approver_name?: string | null;
  escalation_level?: number;
  escalated_to?: string | null;
  escalated_to_name?: string | null;
};

export type Peers = { department: string; size: number; read: number; write: number };

export function leaseChoices(asked: number | null | undefined): number[] {
  if (!asked || asked < HOUR) return [];
  return [...new Set([...SHORTER.filter((seconds) => seconds < asked), asked])];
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

export function noticeOutcome(notice: { outcome?: string | null }): string | null {
  return notice.outcome ? OUTCOMES[notice.outcome] || null : null;
}

export function peerLine(peers: Peers | null | undefined, role: string): string | null {
  if (!peers) return null;
  if (!peers.size) return `Nobody else in ${peers.department}`;
  const held = role === "write" ? peers.write : peers.read;
  const others = peers.size === 1 ? "other" : "others";
  return `${held} of ${peers.size} ${others} in ${peers.department} ${held === 1 ? "holds" : "hold"} ${role}`;
}

export function slaHours(seconds: number): string {
  if (seconds < HOUR) return `${Math.round(seconds / 60)} min`;
  return `${Math.round((seconds / HOUR) * 10) / 10} h`;
}

export function approvalCounts(items: { risk?: string | null; escalated?: boolean }[]): { high: number; escalated: number; routine: number } {
  const high = items.filter((item) => (item.risk || "").toLowerCase() === "high").length;
  return { high, escalated: items.filter((item) => item.escalated).length, routine: items.length - high };
}
