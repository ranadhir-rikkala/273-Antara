-- Who uploaded each version of a document and why. Additive and safe to run on a live database.
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS uploaded_by text;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS note text;
