export type Countable = { kind: string; open: boolean; pending?: boolean };
export type RequestCounts = { open: number; approvals: number; tickets: number };

export function requestCounts(items: Countable[] | null | undefined): RequestCounts {
  const open = (items || []).filter((item) => item.open && (item.kind !== "access" || item.pending));
  const approvals = open.filter((item) => item.kind === "access").length;
  return { open: open.length, approvals, tickets: open.length - approvals };
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

export function openSplit({ open, approvals, tickets }: RequestCounts): string {
  if (!open) return "nothing waiting on anyone";
  const parts = [
    approvals ? `${plural(approvals, "access ask", "access asks")} with an approver` : "",
    tickets ? `${plural(tickets, "ticket", "tickets")} with the service desk` : "",
  ];
  return parts.filter(Boolean).join(" · ");
}
