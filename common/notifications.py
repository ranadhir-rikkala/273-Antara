from collections.abc import Sequence
from typing import Any

from psycopg_pool import AsyncConnectionPool

FEED_LIMIT = 50


def _ids(notification_ids: Sequence[int] | None) -> list[int] | None:
    return None if notification_ids is None else list(notification_ids)


class PostgresNotifier:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO notifications (user_id, kind, title, body, link, subject_id) "
                "SELECT DISTINCT unnest(%s::text[]), %s, %s, %s, %s, NULLIF(%s, '')",
                (list(user_ids), kind, title, body, link, subject),
            )

    async def notify_group(self, group: str, kind: str, title: str, body: str, link: str, subject: str = "") -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO notifications (user_id, kind, title, body, link, subject_id) "
                "SELECT user_id, %s, %s, %s, %s, NULLIF(%s, '') FROM directory_users "
                "WHERE active AND %s = ANY(groups)",
                (kind, title, body, link, subject, group),
            )


class PostgresNotificationFeed:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def recent(self, user_id: str, limit: int = FEED_LIMIT) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT n.notification_id, n.kind, n.title, n.body, n.link, n.read_at IS NOT NULL, n.created_at, "
                    "COALESCE(a.status, r.status), coalesce(s.escalation_level, 0), "
                    "coalesce(e.display_name, s.escalated_to), coalesce(d.display_name, a.decided_by) "
                    "FROM notifications n "
                    "LEFT JOIN approvals a ON n.subject_id IS NOT NULL AND a.approval_id::text = n.subject_id "
                    "LEFT JOIN role_changes r ON n.subject_id IS NOT NULL AND r.change_id::text = n.subject_id "
                    "LEFT JOIN directory_users d ON d.user_id = a.decided_by "
                    "LEFT JOIN LATERAL (SELECT escalation_level, escalated_to FROM approval_steps "
                    "WHERE n.subject_id IS NOT NULL AND request_id = n.subject_id AND approver_id = n.user_id "
                    "AND escalation_level > 0 AND escalated_to IS DISTINCT FROM n.user_id "
                    "ORDER BY position DESC LIMIT 1) s ON true "
                    "LEFT JOIN directory_users e ON e.user_id = s.escalated_to "
                    "WHERE n.user_id = %s ORDER BY n.created_at DESC, n.notification_id DESC LIMIT %s",
                    (user_id, limit),
                )
            ).fetchall()
        keys = ("notification_id", "kind", "title", "body", "link", "read")
        return [
            {
                **dict(zip(keys, row[:6], strict=True)),
                "created_at": row[6].isoformat(),
                "subject_status": row[7],
                "escalation_level": row[8],
                "escalated_to": row[9],
                "decided_by": row[10],
            }
            for row in rows
        ]

    async def mark_read(self, user_id: str, notification_ids: Sequence[int] | None = None) -> int:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "UPDATE notifications SET read_at = now() WHERE user_id = %s AND read_at IS NULL "
                "AND (%s::bigint[] IS NULL OR notification_id = ANY(%s::bigint[]))",
                (user_id, _ids(notification_ids), _ids(notification_ids)),
            )
            return cursor.rowcount
