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
