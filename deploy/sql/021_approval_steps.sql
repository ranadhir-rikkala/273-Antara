-- Multi-step approvals: each request (an access approval or a role change) gets an ordered chain of steps,
-- a timeline of what happened to it, and approvers can hand their steps to a peer while away.
-- Additive and safe to run on a live database. Requests without a chain keep working as one step.
CREATE TABLE IF NOT EXISTS approval_chains (
    request_id text PRIMARY KEY,
    request_kind text NOT NULL,
    requester_id text NOT NULL,
    subject_id text NOT NULL,
    summary text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS approval_steps (
    request_id text NOT NULL REFERENCES approval_chains (request_id) ON DELETE CASCADE,
    position int NOT NULL,
    total int NOT NULL,
    kind text NOT NULL,
    approver_id text,
    approver_group text NOT NULL DEFAULT '',
    reason text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'WAITING',
    escalation_level int NOT NULL DEFAULT 0,
    escalated_to text,
    delegated_from text,
    activated_at timestamptz,
    due_at timestamptz,
    decided_by text,
    decided_at timestamptz,
    note text,
    PRIMARY KEY (request_id, position)
);
CREATE INDEX IF NOT EXISTS approval_steps_pending_idx ON approval_steps (approver_id) WHERE status = 'PENDING';

CREATE TABLE IF NOT EXISTS approval_events (
    event_id bigserial PRIMARY KEY,
    request_id text NOT NULL REFERENCES approval_chains (request_id) ON DELETE CASCADE,
    position int,
    kind text NOT NULL,
    actor_id text,
    target text,
    note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS approval_events_request_idx ON approval_events (request_id, event_id);

CREATE TABLE IF NOT EXISTS approval_delegations (
    delegator_id text PRIMARY KEY,
    delegate_id text NOT NULL,
    reason text NOT NULL DEFAULT '',
    starts_at timestamptz NOT NULL DEFAULT now(),
    ends_at timestamptz NOT NULL
);
