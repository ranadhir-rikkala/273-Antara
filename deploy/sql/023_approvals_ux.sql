-- Approvals UX: the lease the requester asked for, and which request a notification is about.
-- Additive and safe to rerun on a live database.
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS requested_seconds integer;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS subject_id text;
CREATE INDEX IF NOT EXISTS notifications_subject_idx ON notifications (subject_id) WHERE subject_id IS NOT NULL;
