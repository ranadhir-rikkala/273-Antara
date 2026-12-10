from collections.abc import Sequence
from typing import Any

from psycopg import AsyncConnection

from common.models import ApprovalStep

STEP_COLUMNS = (
    "request_id, position, total, kind, approver_id, approver_group, reason, status, escalation_level, "
    "escalated_to, delegated_from, decided_by"
)
STEP_KEYS = tuple(STEP_COLUMNS.split(", "))
VIEW_KEYS = (
    "approver_name",
    "escalated_to_name",
    "decided_by_name",
    "delegated_from_name",
    "activated_at",
    "due_at",
    "decided_at",
    "note",
)
EVENT_KEYS = ("position", "kind", "actor_id", "actor_name", "target", "target_name", "note", "at")


def _stamp(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


async def chain_views(conn: AsyncConnection, request_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    ids = list(dict.fromkeys(request_ids))
    if not ids:
        return {}
    steps = await (
        await conn.execute(
            "SELECT s.request_id, s.position, s.total, s.kind, s.approver_id, s.approver_group, s.reason, s.status, "
            "s.escalation_level, s.escalated_to, s.delegated_from, s.decided_by, a.display_name, e.display_name, "
            "d.display_name, f.display_name, s.activated_at, s.due_at, s.decided_at, s.note "
            "FROM approval_steps s "
            "LEFT JOIN directory_users a ON a.user_id = s.approver_id "
            "LEFT JOIN directory_users e ON e.user_id = s.escalated_to "
            "LEFT JOIN directory_users d ON d.user_id = s.decided_by "
            "LEFT JOIN directory_users f ON f.user_id = s.delegated_from "
            "WHERE s.request_id = ANY(%s) ORDER BY s.request_id, s.position",
            (ids,),
        )
    ).fetchall()
    events = await (
        await conn.execute(
            "SELECT v.request_id, v.position, v.kind, v.actor_id, a.display_name, v.target, t.display_name, v.note, "
            "v.created_at FROM approval_events v "
            "LEFT JOIN directory_users a ON a.user_id = v.actor_id "
            "LEFT JOIN directory_users t ON t.user_id = v.target "
            "WHERE v.request_id = ANY(%s) ORDER BY v.event_id",
            (ids,),
        )
    ).fetchall()
    views: dict[str, dict[str, Any]] = {}
    for row in steps:
        view = views.setdefault(row[0], {"steps": [], "events": []})
        values = [_stamp(value) for value in row]
        view["steps"].append(dict(zip(STEP_KEYS + VIEW_KEYS, values, strict=True)))
    for row in events:
        view = views.setdefault(row[0], {"steps": [], "events": []})
        view["events"].append(dict(zip(EVENT_KEYS, [_stamp(value) for value in row[1:]], strict=True)))
    return views


async def locked_steps(conn: AsyncConnection, request_id: str) -> list[ApprovalStep]:
    rows = await (
        await conn.execute(
            f"SELECT {STEP_COLUMNS} FROM approval_steps WHERE request_id = %s ORDER BY position FOR UPDATE",
            (request_id,),
        )
    ).fetchall()
    return [ApprovalStep(*row) for row in rows]


async def record_step(
    conn: AsyncConnection,
    request_id: str,
    position: int,
    approver_id: str,
    approved: bool,
    note: str,
    on_behalf_of: str | None,
) -> bool:
    cursor = await conn.execute(
        "UPDATE approval_steps SET status = %s, decided_by = %s, decided_at = now(), note = NULLIF(%s, ''), "
        "due_at = NULL WHERE request_id = %s AND position = %s AND status = 'PENDING'",
        ("APPROVED" if approved else "DENIED", approver_id, note, request_id, position),
    )
    if cursor.rowcount == 0:
        return False
    await conn.execute(
        "INSERT INTO approval_events (request_id, position, kind, actor_id, target, note) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (request_id, position, "approved" if approved else "denied", approver_id, on_behalf_of, note),
    )
    if not approved:
        await conn.execute(
            "UPDATE approval_steps SET status = 'CANCELLED' WHERE request_id = %s AND status = 'WAITING'",
            (request_id,),
        )
    return True
