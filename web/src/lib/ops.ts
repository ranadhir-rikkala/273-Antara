type Firing = { name: string; severity: string; subject: string; system: string };

export type AlertGroup<T extends Firing> = { name: string; severity: string; alerts: T[]; subjects: string[] };

const RANK: Record<string, number> = { critical: 4, error: 3, warning: 2, info: 1 };

export function groupAlerts<T extends Firing>(alerts: T[]): AlertGroup<T>[] {
  const groups = new Map<string, AlertGroup<T>>();
  for (const alert of alerts) {
    const group = groups.get(alert.name) ?? { name: alert.name, severity: alert.severity, alerts: [], subjects: [] };
    group.alerts.push(alert);
    if (alert.subject && !group.subjects.includes(alert.subject)) group.subjects.push(alert.subject);
    if ((RANK[alert.severity] ?? 0) > (RANK[group.severity] ?? 0)) group.severity = alert.severity;
    groups.set(alert.name, group);
  }
  return [...groups.values()];
}

export function podAlerts(alerts: Firing[]): number {
  return alerts.filter((alert) => alert.system === "kubernetes").length;
}

export function nodeLabels(names: string[]): Record<string, string> {
  const parts = names.map((name) => name.split("-"));
  let shared = 0;
  if (names.length > 1) {
    const shortest = Math.min(...parts.map((part) => part.length)) - 1;
    while (shared < shortest && parts.every((part) => part[shared] === parts[0][shared])) shared += 1;
  }
  return Object.fromEntries(names.map((name, index) => [name, parts[index].slice(shared).join("-")]));
}
