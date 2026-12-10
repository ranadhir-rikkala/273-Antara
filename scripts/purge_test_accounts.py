import argparse
import asyncio
import os
import sys
from collections.abc import Mapping, Sequence

from psycopg import AsyncConnection

from common.names import TestAccounts

DESCRIPTION = """Remove what the eval suite (eval-*) and the answer keeper (warm-*) left in the live database.

Deletes their tickets with comments, incidents only they reported, approvals, approval chains, grants with
their governance findings, usage and review items, tool runs, notifications and audit rows.
Rows from real people are never touched.
Run it in an API pod: cd /app && python -m scripts.purge_test_accounts --dry-run, then without --dry-run."""

ONLY_TEST_REPORTS = (
    "SELECT i.incident_id FROM incidents i WHERE EXISTS (SELECT 1 FROM incident_reports r "
    "WHERE r.incident_id = i.incident_id) AND NOT EXISTS (SELECT 1 FROM incident_reports r "
    "WHERE r.incident_id = i.incident_id AND r.reporter_id !~ %(pattern)s) "
    "AND NOT EXISTS (SELECT 1 FROM alerts a WHERE a.incident_id = i.incident_id)"
)
TEST_GRANTS = "SELECT grant_id::text FROM access_grants WHERE requester_id ~ %(pattern)s"
PURGES = (
    (
        "ticket_comments",
        "DELETE FROM ticket_comments c USING tickets t "
        "WHERE c.ticket_id = t.ticket_id AND t.requester_id ~ %(pattern)s",
    ),
    ("tickets", "DELETE FROM tickets WHERE requester_id ~ %(pattern)s"),
    (
        "incidents",
        f"WITH doomed AS ({ONLY_TEST_REPORTS}), "
        "updates AS (DELETE FROM incident_updates WHERE incident_id IN (SELECT incident_id FROM doomed)), "
        "reports AS (DELETE FROM incident_reports WHERE incident_id IN (SELECT incident_id FROM doomed)) "
        "DELETE FROM incidents WHERE incident_id IN (SELECT incident_id FROM doomed)",
    ),
    ("approval_chains", "DELETE FROM approval_chains WHERE requester_id ~ %(pattern)s"),
    ("approvals", "DELETE FROM approvals WHERE requester_id ~ %(pattern)s"),
    (
        "governance_recommendations",
        f"DELETE FROM governance_recommendations WHERE holder_id ~ %(pattern)s OR grant_id IN ({TEST_GRANTS})",
    ),
    ("access_usage", f"DELETE FROM access_usage WHERE grant_id IN ({TEST_GRANTS})"),
    ("access_review_items", "DELETE FROM access_review_items WHERE holder_id ~ %(pattern)s"),
    ("access_grants", "DELETE FROM access_grants WHERE requester_id ~ %(pattern)s"),
    ("tool_actions", "DELETE FROM tool_actions WHERE user_id ~ %(pattern)s"),
    ("notifications", "DELETE FROM notifications WHERE user_id ~ %(pattern)s"),
    (
        "audit_log",
        "DELETE FROM audit_log WHERE actor_id ~ %(pattern)s OR coalesce(detail->>'user', '') ~ %(pattern)s",
    ),
)


async def purge(conn: AsyncConnection) -> dict[str, int]:
    removed = {}
    for table, sql in PURGES:
        cursor = await conn.execute(sql, {"pattern": TestAccounts.PATTERN})
        removed[table] = cursor.rowcount
    return removed


async def remove(conn: AsyncConnection, dry_run: bool = False) -> dict[str, int]:
    async with conn.transaction(force_rollback=dry_run):
        return await purge(conn)


def table(title: str, numbers: Mapping[str, int]) -> str:
    return "\n".join([title, *(f"  {name:<18}{count:>7}" for name, count in numbers.items())])


async def apply(url: str, dry_run: bool) -> str:
    async with await AsyncConnection.connect(url) as conn:
        removed = await remove(conn, dry_run)
    return table("Would remove:" if dry_run else "Removed:", removed)


def run(argv: Sequence[str] | None, env: Mapping[str, str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.purge_test_accounts",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--dry-run", action="store_true", help="count the rows and change nothing")
    args = parser.parse_args(argv)
    url = env.get("DATABASE_URL")
    if not url:
        print("Set DATABASE_URL to the database to clean.", file=sys.stderr)
        return 2
    print(asyncio.run(apply(url, args.dry_run)))
    return 0


if __name__ == "__main__":
    sys.exit(run(None, os.environ))
