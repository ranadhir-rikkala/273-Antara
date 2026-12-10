import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { canSeeAccess, isSelf, manages, viewerIs, type ActionContext } from "./actions";
import type { Person } from "./model";

export type Grant = {
  grant_id: string;
  requester_id: string;
  system: string;
  role: string;
  granted_at: string | null;
  expires_at: string | null;
  resource_id: string | null;
  kind: string | null;
  risk: string | null;
  live_system: boolean;
  console_url: string;
};

export type PersonAccess = {
  person: { user_id: string; display_name: string; title: string; department: string; manager: string | null; cloud_principal: string };
  grants: Grant[];
  can_change: boolean;
};

export type PersonStats = { grants: number | null; pending: number | null; loading: boolean };

const TTL = 15000;
const cache = new Map<string, { at: number; value: Promise<unknown> }>();

function cached<T>(key: string, load: () => Promise<T>): Promise<T> {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < TTL) return hit.value as Promise<T>;
  const value = load();
  cache.set(key, { at: Date.now(), value });
  value.catch(() => cache.delete(key));
  return value;
}

export function personAccess(viewer: string, id: string) {
  return cached(`${viewer}:access:${id}`, () => api<PersonAccess>(`/access/people/${encodeURIComponent(id)}`));
}

function waitingApprovals(viewer: string) {
  return cached(`${viewer}:approvals`, () => api<{ requester_id: string }[]>("/approvals"));
}

function myRequests(viewer: string) {
  return cached(`${viewer}:requests`, () => api<{ kind: string; status: string; open: boolean }[]>("/me/requests"));
}

export function usePersonStats(person: Person | null, context: ActionContext): PersonStats {
  const viewer = context.viewer?.user ?? "";
  const id = person?.user_id ?? "";
  const roleChanges = person ? context.directory.changes.filter((change) => change.user_id === id && change.status === "PENDING").length : 0;
  const [state, setState] = useState<{ id: string; grants: number | null; pending: number | null; sees: boolean; loading: boolean }>({ id: "", grants: null, pending: null, sees: false, loading: false });
  useEffect(() => {
    if (!person || !viewer) return;
    let live = true;
    const self = isSelf(person, context);
    const approver = viewerIs(context, "managers", "security-leads");
    const sees = self || manages(person, context) || viewerIs(context, "security-leads");
    setState({ id, grants: null, pending: null, sees, loading: true });
    const grants = canSeeAccess(person, context) ? personAccess(viewer, id).then((view) => view.grants.length, () => null) : Promise.resolve(null);
    const pending = Promise.all([
      approver && !self ? waitingApprovals(viewer).then((items) => items.filter((item) => item.requester_id === id).length, () => 0) : Promise.resolve(0),
      self ? myRequests(viewer).then((items) => items.filter((item) => item.kind === "access" && item.open && item.status.startsWith("Waiting")).length, () => 0) : Promise.resolve(0),
    ]).then(([approvals, mine]) => approvals + mine);
    Promise.all([grants, pending]).then(([grantCount, pendingCount]) => live && setState({ id, grants: grantCount, pending: pendingCount, sees, loading: false }));
    return () => {
      live = false;
    };
  }, [id, viewer]);
  const current = state.id === id;
  return {
    grants: current ? state.grants : null,
    pending: current && state.pending !== null && (state.sees || roleChanges > 0) ? state.pending + roleChanges : null,
    loading: !current || state.loading,
  };
}
