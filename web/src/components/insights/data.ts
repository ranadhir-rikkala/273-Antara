import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";

export type Range = "24h" | "7d" | "30d";
export type SeriesData = { buckets: string[]; series: { key: string; values: number[] }[] };
export type Count = { key: string; count: number; label?: string };
export type Spread = { median: number | null; p90: number | null; count: number };
type Dated = { window: Range; generated_at: string };

export type Overview = Dated & {
  tiles: {
    answers: number; answers_previous: number; answers_change: number | null; grounded_rate: number | null; cache_hit_rate: number | null;
    tickets_open: number; tickets_overdue: number; tickets_unassigned: number; approvals_pending: number; approvals_escalated: number;
    incidents_open: number; incident_reports_open: number; grants_active: number; grants_expiring: number; grants_overdue: number;
    documents_ready: number; documents_total: number; embedding_coverage: number | null;
  };
  trend: SeriesData;
  attention: { kind: string; tone: "bad" | "warn" | ""; title: string; detail: string; at: string; href: string }[];
};

export type Assistant = Dated & {
  tiles: {
    questions: number; answered: number; refused: number; blocked: number; grounded_rate: number | null; searches: number;
    cache_served: number; cache_hit_rate: number | null; handoffs: number; handoff_rate: number | null; interventions: number;
    cache_entries: number; cache_hits_lifetime: number;
  };
  outcomes: SeriesData;
  searches: SeriesData;
  guardrails: Count[];
  tools: { tool: string; runs: number; completed: number; median_seconds: number | null }[];
  askers: Count[];
};

export type Desk = Dated & {
  tiles: { open: number; unassigned: number; overdue: number; opened: number; resolved: number; within_sla_rate: number | null; handoffs: number };
  resolve_seconds: Spread;
  first_response_seconds: Spread;
  flow: SeriesData;
  by_priority: Count[];
  by_status: Count[];
  ageing: Count[];
  load: { key: string; open: number; resolved: number }[];
  attention: { ticket_id: string; reference: string; title: string; priority: string; status: string; assignee_id: string | null; created_at: string; due_at: string; overdue: boolean }[];
};

export type Approvals = Dated & {
  tiles: { pending: number; escalated: number; requested: number; decided: number; approval_rate: number | null; escalation_rate: number | null; expired: number };
  split: Count[];
  requested: SeriesData;
  decisions: SeriesData;
  decision_seconds: Spread;
  approvers: { key: string; approved: number; denied: number }[];
  systems: Count[];
  pending: { approval_id: string; requester_id: string; system: string; role: string; escalated: boolean; created_at: string; waiting_seconds: number }[];
};

export type Grant = { grant_id: string; requester_id: string; system: string; role: string; granted_at: string; expires_at: string; seconds_left: number };

export type Access = Dated & {
  tiles: { active: number; leased: number; permanent: number; expiring: number; overdue: number; issued: number; revoked: number };
  by_access: Count[];
  flow: SeriesData;
  expiring: Grant[];
  overdue: Grant[];
  lease_seconds: Spread;
  requesters: Count[];
};

export type Incidents = Dated & {
  tiles: { open: number; opened: number; resolved: number; reports: number; reports_per_incident: number | null; deduplicated: number };
  flow: SeriesData;
  reports: SeriesData;
  resolve_seconds: Spread;
  first_update_seconds: Spread;
  reporters: Count[];
  systems: { key: string; open: number; total: number }[];
  open: { incident_id: string; title: string; system: string | null; reporters: number; created_at: string; age_seconds: number }[];
};

export type Knowledge = Dated & {
  tiles: {
    documents: number; ready: number; in_flight: number; failed: number; chunks: number; embedded: number; coverage: number | null;
    missing: number; stuck: number; cold: number; uploads: number;
  };
  status: Count[];
  missing: { document_id: string; title: string; chunks: number; embedded: number }[];
  stuck: { document_id: string; title: string; status: string; since: string }[];
  groups: Count[];
  uploads: SeriesData;
  ready_seconds: Spread;
  top: { document_id: string; title: string | null; count: number }[];
  cold: { document_id: string; title: string }[];
  unanswered: { run_id: string; at: string; query: string | null; asked_by: string | null }[];
  cache_top: { question: string; hits: number; created_at: string }[];
  deletions: { requested: number; finished: number; median_seconds: number | null };
};

export type Activity = Dated & {
  tiles: { events: number; actors: number; ops_events: number };
  heatmap: { days: string[]; grid: number[][]; max: number };
  volume: SeriesData;
  families: Count[];
  actions: Count[];
  actors: Count[];
  ops_kinds: Count[];
  ops_events: { kind: string; actor: string; detail: Record<string, unknown>; at: string }[];
};

export type Now = {
  generated_at: string;
  period: { start: string; end: string };
  solved_without_ticket: { rate: number | null; solved: number; questions: number; handoffs: number; unresolved: number };
  time_to_access_seconds: { median: number | null; p90: number | null; count: number };
  weekly_active: number;
  people: number;
};

export function values(data: SeriesData, key: string): number[] {
  return data.series.find((item) => item.key === key)?.values || data.buckets.map(() => 0);
}

export function useInsight<T>(area: string, range: Range, extra = "") {
  const { tick, identity } = useSession();
  const [state, setState] = useState<{ key: string; data: T } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = `${area}?window=${range}${extra}`;
  useEffect(() => {
    if (!identity) return;
    let live = true;
    api<T>(`/insights/${key}`).then(
      (data) => live && (setState({ key, data }), setError(null)),
      (failure: Error) => live && setError(failure.message),
    );
    return () => {
      live = false;
    };
  }, [key, tick, identity]);
  return { data: state?.data ?? null, stale: state !== null && state.key !== key, error };
}
