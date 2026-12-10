UPDATE oncall_contacts
SET label = CASE label WHEN 'Demo on-call email' THEN 'On-call email' ELSE 'On-call phone' END
WHERE label IN ('Demo on-call email', 'Demo on-call phone');
