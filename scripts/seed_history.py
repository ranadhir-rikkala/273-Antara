import argparse
import asyncio
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from common.names import Synthetic
from scripts.history import DAYS, GROUPS_KEY, MIN_DAYS, SEED, History, counts, generate

DESCRIPTION = f"""Write about 90 days of synthetic Northwind Ledger history for the Impact page.

The history covers thirteen Northwind Ledger people: questions and answers, guardrail events, tool actions,
tickets with comments, approvals with routes and decisions, access grants with leases and
revocations, incidents with reports, and answer-cache hits. It has weekday and working-hour
seasonality, an adoption S-curve, deflection rising from about 35% to about 70%, more policy
auto-approvals, time to access falling from days to minutes, and two incident spikes.
The same --seed and --until always give the same history.

How synthetic rows are marked (only marked rows are ever changed or removed):
  uuid keys     tickets, approvals, access_grants, incidents and answer_cache ids look like
                {Synthetic.UUID_PREFIX}-xxxx-0xxx-xxxx-xxxxxxxxxxxx. gen_random_uuid() always writes
                version 4, so no real row can match.
  text keys     run ids, approval keys, tool idempotency keys and incident report ids start
                with {Synthetic.KEY_PREFIX}
  audit_log     every detail carries "{Synthetic.FLAG}": true
  children      ticket comments and incident updates belong to a marked ticket or incident that
                is already resolved, and the API refuses comments and updates on resolved items
  answer_cache  rows use the groups key {GROUPS_KEY}, which no real user has, so they are never served

Seeding runs in one transaction: it removes the marked rows, then writes the history again, so
running it twice leaves the same history. --purge removes the marked rows and writes nothing.
Connects with DATABASE_URL. Point it at a local or throwaway database; /insights/impact reports the
share of synthetic rows so the page can label them.
"""
VECTOR = "[" + ",".join(["1"] + ["0"] * 767) + "]"
JSON = frozenset({"arguments", "result", "detail", "citations"})
CASTS = {"embedding": "::vector", "version_ids": "::uuid[]"}
EXTRA: dict[str, Any] = {"embedding": VECTOR, "citations": [], "version_ids": []}
TABLES = (
    (
        "tickets",
        "tickets",
        (
            "ticket_id",
            "title",
            "description",
            "priority",
            "status",
            "requester_id",
            "assignee_id",
            "handoff_run_id",
            "created_at",
            "updated_at",
        ),
    ),
    ("comments", "ticket_comments", ("ticket_id", "author_id", "text", "created_at")),
    (
        "approvals",
        "approvals",
        (
            "approval_id",
            "approval_key",
            "run_id",
            "requester_id",
            "system",
            "role",
            "reason",
            "status",
            "decided_by",
            "decided_at",
            "escalated",
            "decision_note",
            "approver_id",
            "approver_group",
            "risk",
            "resource_id",
            "target",
            "route_note",
            "auto_approve",
            "created_at",
        ),
    ),
    (
        "grants",
        "access_grants",
        ("grant_id", "run_id", "requester_id", "system", "role", "granted_at", "expires_at", "revoked_at"),
    ),
    (
        "tool_actions",
        "tool_actions",
        ("idempotency_key", "tool", "arguments", "user_id", "status", "result", "created_at", "completed_at"),
    ),
    (
        "incidents",
        "incidents",
        ("incident_id", "title", "embedding", "system", "status", "reporter_count", "created_at", "updated_at"),
    ),
    ("reports", "incident_reports", ("report_id", "incident_id", "reporter_id", "text", "created_at")),
    ("updates", "incident_updates", ("incident_id", "author_id", "kind", "text", "created_at")),
    (
        "cache",
        "answer_cache",
        ("cache_id", "question", "embedding", "groups_key", "answer", "citations", "version_ids", "hits", "created_at"),
    ),
    ("audit", "audit_log", ("actor_id", "action", "detail", "created_at")),
)
PURGES = (
    ("ticket_comments", "DELETE FROM ticket_comments WHERE ticket_id::text LIKE %(pattern)s"),
    ("tickets", "DELETE FROM tickets WHERE ticket_id::text LIKE %(pattern)s"),
    ("incident_updates", "DELETE FROM incident_updates WHERE incident_id::text LIKE %(pattern)s"),
    (
        "incident_reports",
        "DELETE FROM incident_reports WHERE incident_id::text LIKE %(pattern)s AND starts_with(report_id, %(key)s)",
    ),
    ("incidents", "DELETE FROM incidents WHERE incident_id::text LIKE %(pattern)s"),
    ("access_grants", "DELETE FROM access_grants WHERE grant_id::text LIKE %(pattern)s"),
    ("approvals", "DELETE FROM approvals WHERE approval_id::text LIKE %(pattern)s"),
    ("tool_actions", "DELETE FROM tool_actions WHERE starts_with(idempotency_key, %(key)s)"),
    ("answer_cache", "DELETE FROM answer_cache WHERE cache_id::text LIKE %(pattern)s AND groups_key = %(groups)s"),
    ("audit_log", "DELETE FROM audit_log WHERE detail @> %(flag)s"),
)


def markers() -> dict[str, Any]:
    return {
        "pattern": Synthetic.UUID_PATTERN,
        "key": Synthetic.KEY_PREFIX,
        "groups": GROUPS_KEY,
        "flag": Jsonb({Synthetic.FLAG: True}),
    }


def statement(table: str, columns: Sequence[str]) -> str:
    values = ", ".join(f"%({column})s{CASTS.get(column, '')}" for column in columns)
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({values})"


def prepared(row: dict[str, Any], columns: Sequence[str]) -> dict[str, Any]:
    full = {**EXTRA, **row}
    return {column: Jsonb(full[column]) if column in JSON else full[column] for column in columns}


async def purge(conn: AsyncConnection) -> dict[str, int]:
    removed = {}
    for table, sql in PURGES:
        cursor = await conn.execute(sql, markers())
        removed[table] = cursor.rowcount
    return removed


async def insert(conn: AsyncConnection, history: History) -> dict[str, int]:
    written = {}
    async with conn.cursor() as cursor:
        for name, table, columns in TABLES:
            rows = [prepared(row, columns) for row in getattr(history, name)]
            if rows:
                await cursor.executemany(statement(table, columns), rows)
            written[table] = len(rows)
    return written


async def replace(conn: AsyncConnection, history: History) -> tuple[dict[str, int], dict[str, int]]:
    async with conn.transaction():
        removed = await purge(conn)
        written = await insert(conn, history)
    return removed, written


async def remove(conn: AsyncConnection) -> dict[str, int]:
    async with conn.transaction():
        return await purge(conn)


def anchor(moment: datetime) -> datetime:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.seed_history",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--days", type=int, default=DAYS, help=f"length of the history, at least {MIN_DAYS}")
    parser.add_argument("--seed", type=int, default=SEED, help="random seed; the same seed gives the same history")
    parser.add_argument(
        "--until", type=datetime.fromisoformat, default=None, help="end of the history (ISO time); default: this hour"
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--purge", action="store_true", help="remove the synthetic rows and write nothing")
    action.add_argument("--dry-run", action="store_true", help="show what would be written, touch no database")
    args = parser.parse_args(argv)
    if args.days < MIN_DAYS:
        parser.error(f"--days must be at least {MIN_DAYS}")
    return args


def table(title: str, numbers: Mapping[str, int]) -> str:
    return "\n".join([title, *(f"  {name:<18}{count:>7}" for name, count in numbers.items())])


async def apply(url: str, args: argparse.Namespace, history: History) -> str:
    async with await AsyncConnection.connect(url) as conn:
        if args.purge:
            return table("Removed synthetic rows:", await remove(conn))
        removed, written = await replace(conn, history)
    return f"{table('Removed earlier synthetic rows:', removed)}\n{table('Wrote synthetic rows:', written)}"


def run(argv: Sequence[str] | None, env: Mapping[str, str]) -> int:
    args = parse(argv)
    end = anchor(args.until or datetime.now(UTC))
    url = env.get("DATABASE_URL")
    if not args.dry_run and not url:
        print("Set DATABASE_URL to the database to seed.", file=sys.stderr)
        return 2
    history = History() if args.purge else generate(end, args.days, args.seed)
    if args.dry_run:
        print(table(f"Would write {args.days} days ending {end.isoformat()}:", counts(history)))
        return 0
    print(asyncio.run(apply(url, args, history)))
    return 0


if __name__ == "__main__":
    sys.exit(run(None, os.environ))
