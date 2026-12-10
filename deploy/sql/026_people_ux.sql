DELETE FROM document_acl a
USING documents d
WHERE a.document_id = d.document_id
  AND d.title = 'hr-compensation-confidential.md'
  AND a.group_name NOT IN ('managers', 'people-ops', 'executives');

INSERT INTO document_acl (document_id, group_name)
SELECT d.document_id, g.group_name
FROM documents d
CROSS JOIN unnest(ARRAY['managers', 'people-ops', 'executives']) AS g (group_name)
WHERE d.title = 'hr-compensation-confidential.md'
ON CONFLICT DO NOTHING;

DELETE FROM answer_cache c
USING document_versions v
JOIN documents d ON d.document_id = v.document_id
WHERE d.title = 'hr-compensation-confidential.md'
  AND v.version_id = ANY (c.version_ids);
