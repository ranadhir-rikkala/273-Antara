import type { Tone } from "@/components/page";

export type Kind = "joiner" | "mover" | "leaver";

export type PlannedGrant = { resource_id: string; name: string; role: string; why: string; risk: string; live: boolean; policy_id: string };
export type PlannedRevoke = { grant_id: string; system: string; role: string; why: string; live: boolean };

export type Plan = {
  kind: Kind;
  user_id: string;
  display_name: string;
  grants: PlannedGrant[];
  revokes: PlannedRevoke[];
  keeps: PlannedRevoke[];
  cancels: number;
  reroutes: number;
  owed: number;
  owned: string[];
  reports: string[];
  handover_to: string | null;
  handover_name: string;
  disable: boolean;
  overlap_seconds: number;
  notes: string[];
};

export type Step = { key: string; title: string; detail: Record<string, unknown>; created_at: string | null };

export type LifecycleEvent = {
  event_id: string;
  user_id: string;
  kind: Kind;
  status: string;
  actor_id: string;
  source: string;
  reason: string;
  summary: Record<string, unknown>;
  created_at: string | null;
  finished_at: string | null;
  steps?: Step[];
};

export type Policy = { policy_id: string; resource_id: string; role: string; department: string; group: string; description: string; resource: string | null };

export type LifecycleView = { events: LifecycleEvent[]; policies: Policy[]; departments: string[]; can_onboard: boolean; manageable: string[] };

export type Ask = { kind: Kind; user_id: string; display_name: string; title: string; department: string; manager_id: string; group: string; reason: string };

export const KIND_LABEL: Record<Kind, string> = { joiner: "Onboarded", mover: "Moved", leaver: "Offboarded" };
export const KIND_VERB: Record<Kind, string> = { joiner: "Onboard", mover: "Move", leaver: "Offboard" };

export const STATUS: Record<string, [Tone, string]> = {
  RUNNING: ["warn", "In progress"],
  COMPLETED: ["good", "Done"],
  PARTIAL: ["bad", "Needs attention"],
  FAILED: ["bad", "Failed"],
};

export function statusOf(status: string): [Tone, string] {
  return STATUS[status] ?? ["", status.toLowerCase()];
}

export function sourceLabel(source: string) {
  return source === "scim" ? "Identity provider" : source === "people" ? "People page" : source === "mcp" ? "Assistant" : source;
}

export function duration(seconds: number) {
  if (seconds < 90) return `${seconds} seconds`;
  const minutes = Math.round(seconds / 60);
  return minutes < 90 ? `${minutes} minutes` : `${Math.round(minutes / 60)} hours`;
}

export function userIdFor(name: string) {
  const parts = name.trim().toLowerCase().normalize("NFKD").replace(/[^a-z\s.-]/g, "").split(/\s+/).filter(Boolean);
  if (!parts.length) return "";
  return (parts.length > 1 ? `${parts[0]}.${parts[parts.length - 1]}` : parts[0]).slice(0, 32);
}
