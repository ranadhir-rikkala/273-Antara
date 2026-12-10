WITH cleared AS (
    UPDATE alerts
    SET status = 'resolved', ends_at = now(), last_seen_at = now(), updated_at = now()
    WHERE status = 'firing'
      AND name IN ('Containers not ready', 'Pods restarting')
      AND labels ->> 'k8s.pod.name' LIKE 'signoz-telemetrystore-migrator-%'
    RETURNING alert_id
)
INSERT INTO alert_events (alert_id, kind, actor, detail)
SELECT alert_id, 'resolved', 'antara', 'Cleared: a finished Job pod, which the pod rules no longer watch'
FROM cleared;
