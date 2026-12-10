-- Alerts from SigNoz, the timeline of what people did with them, and who is paged for them.
-- Additive and safe to run on a live database.
CREATE TABLE IF NOT EXISTS alerts (
    alert_id bigserial PRIMARY KEY,
    fingerprint text NOT NULL UNIQUE,
    rule_id text NOT NULL DEFAULT '',
    name text NOT NULL,
    severity text NOT NULL DEFAULT 'warning' CHECK (severity IN ('critical', 'error', 'warning', 'info')),
    status text NOT NULL DEFAULT 'firing' CHECK (status IN ('firing', 'resolved')),
    summary text NOT NULL DEFAULT '',
    description text NOT NULL DEFAULT '',
    system text NOT NULL DEFAULT '',
    labels jsonb NOT NULL DEFAULT '{}',
    source_url text NOT NULL DEFAULT '',
    starts_at timestamptz NOT NULL,
    ends_at timestamptz,
    fired_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    fire_count integer NOT NULL DEFAULT 1,
    acked_by text,
    acked_at timestamptz,
    assignee text,
    silenced_until timestamptz,
    silenced_by text,
    incident_id uuid REFERENCES incidents (incident_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS alerts_status_idx ON alerts (status, updated_at DESC);

CREATE TABLE IF NOT EXISTS alert_events (
    event_id bigserial PRIMARY KEY,
    alert_id bigint NOT NULL REFERENCES alerts (alert_id) ON DELETE CASCADE,
    kind text NOT NULL,
    actor text NOT NULL,
    detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS alert_events_alert_idx ON alert_events (alert_id, created_at);

CREATE TABLE IF NOT EXISTS oncall_contacts (
    contact_id bigserial PRIMARY KEY,
    channel text NOT NULL CHECK (channel IN ('email', 'sms')),
    target text NOT NULL,
    label text NOT NULL DEFAULT '',
    min_severity text NOT NULL DEFAULT 'critical' CHECK (min_severity IN ('critical', 'error', 'warning', 'info')),
    enabled boolean NOT NULL DEFAULT true,
    created_by text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (channel, target)
);

ALTER TABLE deliveries DROP CONSTRAINT IF EXISTS deliveries_channel_check;
ALTER TABLE deliveries ADD CONSTRAINT deliveries_channel_check
    CHECK (channel IN ('slack', 'teams', 'email', 'sms', 'webhook', 'preview'));

ALTER TABLE incidents ALTER COLUMN embedding DROP NOT NULL;
