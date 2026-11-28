CREATE TABLE IF NOT EXISTS accounts (
    username text PRIMARY KEY,
    password_hash text NOT NULL,
    groups text[] NOT NULL,
    disabled boolean NOT NULL DEFAULT false,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
