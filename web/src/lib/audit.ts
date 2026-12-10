export type AuditKind = "all" | "approvals" | "reviews" | "access" | "governance" | "people";
export type AuditPeriod = "7" | "30" | "90" | "365";
export type AuditFilters = { days: AuditPeriod; kind: AuditKind; actor: string };
export type AuditRow = {
  audit_id: string;
  actor_id: string;
  action: string;
  event: string;
  kind: string;
  subject: string;
  detail: Record<string, unknown>;
  created_at: string;
  actor_name?: string;
  about?: string;
  facts?: { label: string; value: string }[];
};

export const AUDIT_KINDS: [AuditKind, string][] = [
  ["all", "Everything"],
  ["approvals", "Approvals"],
  ["reviews", "Access reviews"],
  ["access", "Access changes"],
  ["governance", "Governance agent"],
  ["people", "People and roles"],
];

export const AUDIT_PERIODS: [AuditPeriod, string][] = [
  ["7", "7 days"],
  ["30", "30 days"],
  ["90", "90 days"],
  ["365", "1 year"],
];

const FACTS: Record<string, string> = {
  request_id: "Request",
  approval_id: "Approval",
  recommendation_id: "Recommendation",
  review_id: "Access review",
  item_id: "Review item",
  grant_id: "Grant",
  user_id: "Person",
  change_id: "Role change",
  event_id: "Lifecycle event",
  step: "Approval step",
  on_behalf_of: "On behalf of",
  requester_id: "Requested by",
  request_kind: "Request type",
  summary: "Request",
  workflow_id: "Workflow",
  principal: "Identity",
  locator: "Where",
  holder_id: "Holder",
  reviewer_id: "Reviewer",
};

export function factName(key: string): string {
  if (FACTS[key]) return FACTS[key];
  const words = key.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (value === true) return "yes";
  if (value === false) return "no";
  if (Array.isArray(value)) return value.map(String).join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function detailEntries(detail: Record<string, unknown> | null | undefined): [string, string][] {
  return Object.entries(detail || {}).map(([key, value]) => [factName(key), shown(value)]);
}

export function rowWho(row: AuditRow): string {
  return row.actor_name || row.actor_id;
}

export function rowAbout(row: AuditRow): string {
  if (row.about) return row.about;
  const summary = row.detail?.summary;
  if (typeof summary === "string" && summary) return summary;
  const [key, value] = row.subject.split("=");
  return value ? `${factName(key)} ${value}` : "";
}

export function rowFacts(row: AuditRow): [string, string][] {
  return row.facts ? row.facts.map(({ label, value }) => [label, value]) : detailEntries(row.detail);
}

export function trailQuery({ days, kind, actor }: AuditFilters): string {
  const params = new URLSearchParams({ days });
  if (kind !== "all") params.set("kind", kind);
  if (actor.trim()) params.set("actor", actor.trim());
  return params.toString();
}

export function csvName({ days, kind, actor }: AuditFilters): string {
  const parts = [`antara-audit-${days}d`, kind === "all" ? "" : kind, actor.trim()].filter(Boolean);
  return `${parts.join("-")}.csv`;
}

export const AUDIT_READERS = ["auditors", "security-leads"];
