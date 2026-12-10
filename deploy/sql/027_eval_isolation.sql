DELETE FROM document_acl a
USING documents d
WHERE a.document_id = d.document_id
  AND d.owner_id ~ '^(eval|warm)-'
  AND a.group_name <> 'evaluators';

INSERT INTO document_acl (document_id, group_name)
SELECT d.document_id, 'evaluators'
FROM documents d
WHERE d.owner_id ~ '^(eval|warm)-'
ON CONFLICT DO NOTHING;

DELETE FROM answer_cache c
USING documents d
WHERE d.owner_id ~ '^(eval|warm)-'
  AND d.active_version_id = ANY (c.version_ids);

UPDATE approval_steps s
SET approver_id = 'eval-manager', approver_group = 'managers', escalation_level = 0, escalated_to = NULL,
    delegated_from = NULL
FROM approval_chains c
WHERE c.request_id = s.request_id
  AND (c.requester_id ~ '^(eval|warm)-' OR c.subject_id ~ '^(eval|warm)-')
  AND s.status = 'PENDING'
  AND s.approver_id IS DISTINCT FROM 'eval-manager';

UPDATE approvals
SET approver_id = 'eval-manager', approver_group = 'managers', escalated = false
WHERE status = 'PENDING'
  AND requester_id ~ '^(eval|warm)-'
  AND approver_id IS DISTINCT FROM 'eval-manager';
