export const ROLE_NAMES: Record<string, string> = {
  employees: "Employee",
  "security-leads": "Security lead",
  managers: "Manager",
  operators: "SRE",
  contractors: "Contractor",
  "service-desk": "Service desk",
  "people-ops": "People ops",
  executives: "Executive",
  auditors: "Auditor",
};

const ROLE_ORDER = ["security-leads", "executives", "people-ops", "operators", "auditors", "managers", "service-desk", "contractors", "employees"];

export function roleOf(groups: string[]): string {
  const top = ROLE_ORDER.find((group) => groups.includes(group));
  return top ? ROLE_NAMES[top] : groups.join(", ");
}

export type DemoPerson = { user: string; groups: string[]; role: string; can: string };

export function pickPerson<T extends DemoPerson>(people: T[], asked: string | null, saved: string | null): { person: T; refused: string | null } {
  const find = (user: string | null) => (user ? people.find((item) => item.user === user) : undefined);
  const wanted = find(asked);
  if (wanted) return { person: wanted, refused: null };
  return { person: find(saved) ?? people[0], refused: asked || null };
}

const AUDIENCE_ORDER = ["executives", "security-leads", "people-ops", "managers", "operators", "service-desk", "auditors", "contractors", "employees"];
const PLURAL: Record<string, string> = {
  executives: "Executives",
  "security-leads": "Security leads",
  "people-ops": "People ops",
  managers: "Managers",
  operators: "SREs",
  "service-desk": "Service desk",
  auditors: "Auditors",
  contractors: "Contractors",
  employees: "Employees",
};

export type AudienceKind = "everyone" | "employees" | "restricted";

export function audienceKind(groups: string[]): AudienceKind {
  if (groups.includes("employees") && groups.includes("contractors")) return "everyone";
  return groups.includes("employees") ? "employees" : "restricted";
}

export function audience(groups: string[]): string {
  const kind = audienceKind(groups);
  if (kind === "everyone") return "Everyone";
  if (kind === "employees") return "All employees";
  return AUDIENCE_ORDER.filter((group) => groups.includes(group)).map((group) => PLURAL[group]).join(", ") || groups.join(", ");
}

const AUDIENCE_FILTERS: [AudienceKind, string][] = [
  ["everyone", "Everyone"],
  ["employees", "All employees"],
  ["restricted", "Restricted"],
];

export function audienceFilters(docs: { groups?: string[] | null }[]): [AudienceKind, string][] {
  const kinds = new Set(docs.map((doc) => audienceKind(doc.groups || [])));
  return AUDIENCE_FILTERS.filter(([kind]) => kinds.has(kind));
}

export function authorOf(owner: string | null | undefined): string {
  if (!owner) return "";
  return owner === "seed" ? "IT library" : owner;
}

export const UPLOADERS = ["security-leads", "operators", "service-desk", "managers", "people-ops"];

export function canUpload(groups: string[]): boolean {
  return UPLOADERS.some((group) => groups.includes(group));
}
