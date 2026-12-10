type Component = { id: string; component: string; text?: string; child?: string; children?: string[]; seconds?: number };
type Message = { createSurface?: { components?: Component[] } };

export type RequestFact = { label: string | null; text: string };
export type RequestCardParts = { kind: string; title: string; status: string; seconds: number | null; facts: RequestFact[] };

const LABELLED = /^(Reason|Approver's note): (.*)$/s;
const HEAD = new Set(["kind", "title", "status", "duration"]);

export function requestCard(messages: unknown): RequestCardParts | null {
  if (!Array.isArray(messages)) return null;
  const components = (messages as Message[]).find((message) => message?.createSurface?.components)?.createSurface?.components;
  if (!components) return null;
  const byId = new Map(components.map((component) => [component.id, component]));
  const root = byId.get("root");
  const body = root?.child ? byId.get(root.child) : undefined;
  const order = body?.children ?? [];
  const text = (id: string) => byId.get(id)?.text ?? "";
  const facts = order
    .filter((id) => !HEAD.has(id))
    .map((id) => text(id))
    .filter(Boolean)
    .map((line) => {
      const found = LABELLED.exec(line);
      return found ? { label: found[1], text: found[2] } : { label: null, text: line };
    });
  return { kind: text("kind"), title: text("title"), status: text("status"), seconds: byId.get("duration")?.seconds ?? null, facts };
}
