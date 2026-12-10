export type Person = {
  user_id: string;
  display_name: string;
  title: string;
  department: string;
  manager_id: string | null;
  groups: string[];
  source: string;
  active: boolean;
  can_change: boolean;
};

export type RoleChange = {
  change_id: string;
  user_id: string;
  add: string[];
  remove: string[];
  reason: string;
  requested_by: string;
  status: "PENDING" | "APPROVED" | "REJECTED";
  decided_by: string | null;
  created_at: string | null;
  decided_at: string | null;
  can_decide: boolean;
};

export type DirectoryView = { people: Person[]; changes: RoleChange[]; roles: string[]; grantable?: string[] };

export type Org = {
  byId: Map<string, Person>;
  roots: string[];
  children: Map<string, string[]>;
  parent: Map<string, string | null>;
  teamSize: Map<string, number>;
};

export const CARD_W = 248;
export const CARD_H = 84;
export const COL_GAP = 64;
export const ROW_GAP = 14;
const TREE_GAP = 28;

export function buildOrg(people: Person[]): Org {
  const byId = new Map(people.map((person) => [person.user_id, person]));
  const children = new Map<string, string[]>();
  const parent = new Map<string, string | null>();
  const roots: string[] = [];
  for (const person of people) {
    const boss = person.manager_id && byId.has(person.manager_id) && person.manager_id !== person.user_id ? person.manager_id : null;
    parent.set(person.user_id, boss);
    if (boss) children.set(boss, [...(children.get(boss) ?? []), person.user_id]);
    else roots.push(person.user_id);
  }
  const teamSize = new Map<string, number>();
  const count = (id: string, seen: Set<string>): number => {
    if (seen.has(id)) return 0;
    seen.add(id);
    const total = (children.get(id) ?? []).reduce((sum, child) => sum + 1 + count(child, seen), 0);
    teamSize.set(id, total);
    return total;
  };
  roots.forEach((root) => count(root, new Set()));
  const order = (ids: string[]) =>
    ids.sort((a, b) => (teamSize.get(b) ?? 0) - (teamSize.get(a) ?? 0) || byId.get(a)!.display_name.localeCompare(byId.get(b)!.display_name));
  order(roots);
  children.forEach(order);
  return { byId, roots, children, parent, teamSize };
}

export function chainOf(org: Org, id: string): string[] {
  const chain: string[] = [];
  let current: string | null | undefined = org.parent.get(id);
  while (current && !chain.includes(current)) {
    chain.push(current);
    current = org.parent.get(current);
  }
  return chain;
}

export function managesFor(org: Org, viewer: string, id: string) {
  return chainOf(org, id).includes(viewer);
}

export function withReports(org: Org) {
  return [...org.children.keys()];
}

export type Placed = { id: string; x: number; y: number; depth: number };
export type Edge = { from: string; to: string };
export type Layout = { nodes: Placed[]; byId: Map<string, Placed>; edges: Edge[]; order: string[]; width: number; height: number };

export function layoutOrg(org: Org, roots: string[], expanded: Set<string>): Layout {
  const nodes: Placed[] = [];
  const edges: Edge[] = [];
  const order: string[] = [];
  let cursor = 0;
  const place = (id: string, depth: number, seen: Set<string>): number => {
    seen.add(id);
    order.push(id);
    const placed: Placed = { id, x: depth * (CARD_W + COL_GAP), y: 0, depth };
    nodes.push(placed);
    const kids = expanded.has(id) ? (org.children.get(id) ?? []).filter((kid) => !seen.has(kid)) : [];
    if (!kids.length) {
      placed.y = cursor;
      cursor += CARD_H + ROW_GAP;
      return placed.y;
    }
    const ys = kids.map((kid) => {
      edges.push({ from: id, to: kid });
      return place(kid, depth + 1, seen);
    });
    placed.y = (ys[0] + ys[ys.length - 1]) / 2;
    return placed.y;
  };
  roots.forEach((root, index) => {
    if (index) cursor += TREE_GAP;
    place(root, 0, new Set());
  });
  const depth = nodes.reduce((most, node) => Math.max(most, node.depth), 0);
  return {
    nodes,
    byId: new Map(nodes.map((node) => [node.id, node])),
    edges,
    order,
    width: (depth + 1) * CARD_W + depth * COL_GAP,
    height: Math.max(cursor - ROW_GAP, CARD_H),
  };
}

export function elbow(from: Placed, to: Placed) {
  const x1 = from.x + CARD_W;
  const y1 = from.y + CARD_H / 2;
  const x2 = to.x;
  const y2 = to.y + CARD_H / 2;
  const mid = x1 + COL_GAP / 2;
  const dy = y2 - y1;
  const r = Math.min(10, Math.abs(dy) / 2);
  if (r < 0.5) return `M${x1},${y1} H${x2}`;
  const sign = dy > 0 ? 1 : -1;
  return `M${x1},${y1} H${mid - r} Q${mid},${y1} ${mid},${y1 + sign * r} V${y2 - sign * r} Q${mid},${y2} ${mid + r},${y2} H${x2}`;
}

const DEPARTMENTS: Record<string, [string, string]> = {
  Executive: ["#46597E", "#A9B9DA"],
  Security: ["#C23B2A", "#FF8A7A"],
  IT: ["#0E7490", "#5CC8E6"],
  Engineering: ["#3A4BC9", "#8E9BFF"],
  Finance: ["#12806A", "#4FD0AE"],
  People: ["#B83A78", "#F290C2"],
  Sales: ["#B26A00", "#F3B54A"],
};
const SPARE: [string, string][] = [
  ["#4E6E1E", "#A6D46A"],
  ["#8A5A2B", "#E0B07E"],
  ["#2F6F9F", "#7FBCEB"],
];

export function departmentColour(department: string): [string, string] {
  if (DEPARTMENTS[department]) return DEPARTMENTS[department];
  if (!department) return ["#5F6278", "#A2A6C6"];
  let hash = 0;
  for (const char of department) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return SPARE[hash % SPARE.length];
}

export function departmentStyle(department: string) {
  const [day, night] = departmentColour(department);
  return { "--dept-day": day, "--dept-night": night } as Record<string, string>;
}

export const DEPT_VAR = "[--dept:var(--dept-day)] dark:[--dept:var(--dept-night)]";

export function initials(name: string) {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  return (words.length === 1 ? words[0].slice(0, 2) : words[0][0] + words[words.length - 1][0]).toUpperCase();
}

export function matches(person: Person, query: string) {
  const text = `${person.display_name} ${person.title} ${person.department} ${person.user_id}`.toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((word) => text.includes(word));
}
