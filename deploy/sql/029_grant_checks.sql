ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS verified_at timestamptz;
ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS verified_live boolean;
