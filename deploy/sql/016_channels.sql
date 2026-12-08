-- Outbound channels: notifications is the outbox; the notifier fans each row out into deliveries it sends.
-- Additive and safe to run on a live database; notifications written before it existed are never sent.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns WHERE table_name = 'notifications' AND column_name = 'fanned_out_at'
    ) THEN
        ALTER TABLE notifications ADD COLUMN fanned_out_at timestamptz;
        UPDATE notifications SET fanned_out_at = created_at;
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS notifications_outbox_idx ON notifications (notification_id) WHERE fanned_out_at IS NULL;

ALTER TABLE directory_users ADD COLUMN IF NOT EXISTS email text NOT NULL DEFAULT '';
UPDATE directory_users SET email = user_id || '@northwind.example' WHERE email = '';

CREATE TABLE IF NOT EXISTS deliveries (
    delivery_id bigserial PRIMARY KEY,
    notification_id bigint REFERENCES notifications (notification_id) ON DELETE CASCADE,
    dedupe_key text NOT NULL,
    channel text NOT NULL CHECK (channel IN ('slack', 'teams', 'email', 'webhook', 'preview')),
    target text NOT NULL,
    category text NOT NULL,
    title text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'SENT', 'FAILED', 'SKIPPED')),
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    claimed_until timestamptz,
    claimed_by text,
    last_error text,
    payload jsonb NOT NULL,
    receipt jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    sent_at timestamptz,
    UNIQUE (channel, target, dedupe_key)
);
CREATE INDEX IF NOT EXISTS deliveries_due_idx ON deliveries (next_attempt_at) WHERE status = 'PENDING';
CREATE INDEX IF NOT EXISTS deliveries_recent_idx ON deliveries (created_at DESC);
CREATE INDEX IF NOT EXISTS deliveries_notification_idx ON deliveries (notification_id);

CREATE TABLE IF NOT EXISTS notification_preferences (
    user_id text NOT NULL,
    category text NOT NULL,
    channel text NOT NULL CHECK (channel IN ('chat', 'email')),
    enabled boolean NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, category, channel)
);

CREATE TABLE IF NOT EXISTS notifier_replicas (
    replica_id text PRIMARY KEY,
    host text NOT NULL DEFAULT '',
    channels jsonb NOT NULL DEFAULT '{}',
    started_at timestamptz NOT NULL DEFAULT now(),
    last_seen timestamptz NOT NULL DEFAULT now()
);
