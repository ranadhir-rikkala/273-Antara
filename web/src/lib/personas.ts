export type Persona = "security" | "operator" | "desk" | "auditor" | "executive" | "manager" | "employee";

export const PERSONAS: { key: Persona; label: string; group: string | null; job: string }[] = [
  { key: "security", label: "Security", group: "security-leads", job: "High-risk approvals, policy exceptions and risky access" },
  { key: "operator", label: "Operations", group: "operators", job: "System health, queues, rejections and alerts" },
  { key: "desk", label: "Service desk", group: "service-desk", job: "The ticket queue, SLA and how much the assistant solves" },
  { key: "auditor", label: "Audit", group: "auditors", job: "The audit trail and the evidence behind every approval" },
  { key: "executive", label: "Business", group: "executives", job: "Business impact, adoption, time saved and cost" },
  { key: "manager", label: "My team", group: "managers", job: "Approvals waiting for you and your team's access" },
  { key: "employee", label: "Me", group: null, job: "Your requests, your access and what ends soon" },
];

export function personasFor(groups: string[]): Persona[] {
  return PERSONAS.filter((persona) => persona.group === null || groups.includes(persona.group)).map((persona) => persona.key);
}

export function chosen(groups: string[], saved: string | null | undefined): Persona {
  const open = personasFor(groups);
  return open.find((persona) => persona === saved) ?? open[0];
}
