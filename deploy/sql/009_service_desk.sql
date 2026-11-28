ALTER TABLE tickets ADD COLUMN IF NOT EXISTS assignee_id text;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS handoff_run_id text UNIQUE;

CREATE INDEX IF NOT EXISTS tickets_queue_idx ON tickets (status, created_at);
CREATE INDEX IF NOT EXISTS tickets_requester_idx ON tickets (requester_id, created_at);

CREATE TABLE IF NOT EXISTS ticket_comments (
    comment_id bigserial PRIMARY KEY,
    ticket_id uuid NOT NULL REFERENCES tickets (ticket_id),
    author_id text NOT NULL,
    text text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ticket_comments_ticket_idx ON ticket_comments (ticket_id, created_at);
