from collections.abc import AsyncIterator
from typing import Any

import pytest

from api.lifecycle import activities
from api.lifecycle.operations import LifecycleOperations
from api.lifecycle.services import LifecycleError
from common.models import LifecycleAsk, LifecycleResult, UserContext
from common.names import Workflows

pytestmark = pytest.mark.integration

HELEN = UserContext("helen", ["employees", "people-ops"])


class RecordingClient:
    def __init__(self) -> None:
        self.started: list[tuple[str, Any, str]] = []

    async def start_workflow(self, name: str, request: Any, id: str, task_queue: str) -> None:
        self.started.append((name, request, id))


@pytest.fixture
async def ops(db) -> AsyncIterator[tuple[LifecycleOperations, RecordingClient]]:
    client = RecordingClient()
    yield LifecycleOperations(db, client), client
    async with db.connection() as conn:
        await conn.execute("DELETE FROM directory_users WHERE user_id LIKE 'lc-%'")


async def test_onboarding_previews_birthrights_writes_the_person_and_starts_the_joiner(db, ops) -> None:
    operations, client = ops
    ask = LifecycleAsk("joiner", "lc-nina", "Nina Shah", "Finance analyst", "Finance", "fiona", "employees", "")
    preview = await operations.preview(HELEN, ask)
    assert {(g["resource_id"], g["role"]) for g in preview["plan"]["grants"]} == {
        ("finance-reports", "read"),
        ("analytics-sandbox", "read"),
        ("confluence", "read"),
    }
    started = await operations.start(HELEN, ask)
    assert client.started[0][0] == Workflows.JOINER and client.started[0][2] == started["workflow_id"]
    request = client.started[0][1]
    plan = await activities.plan_lifecycle(request)
    assert plan.runs[0].preset.arguments["birthright"] == plan.grants[0].policy_id
    granted = {grant.label: "COMPLETED" for grant in plan.grants}
    outcome = await activities.finish_lifecycle(LifecycleResult(request, plan, granted, {}, 3.2))
    assert outcome["status"] == "COMPLETED" and len(outcome["granted"]) == 3
    [event] = await operations.timeline(HELEN, "lc-nina")
    assert (event["status"], [step["key"] for step in event["steps"]]) == ("COMPLETED", ["planned", "finished"])
    async with db.connection() as conn:
        welcome = await (
            await conn.execute("SELECT title FROM notifications WHERE user_id = 'lc-nina' AND kind = 'access'")
        ).fetchone()
        principal = await (
            await conn.execute("SELECT cloud_principal FROM directory_users WHERE user_id = 'lc-nina'")
        ).fetchone()
    assert welcome == ("Welcome, Nina: your access is ready",)
    assert principal[0].startswith("persona-lc-nina@")
    with pytest.raises(LifecycleError, match="already"):
        await operations.start(HELEN, ask)


async def test_offboarding_locks_the_person_out_and_leaves_nothing_behind(db, ops) -> None:
    operations, client = ops
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO directory_users (user_id, display_name, department, manager_id, groups) VALUES "
            "('lc-leo', 'Leo Test', 'Engineering', 'carol', '{employees}'), "
            "('lc-kid', 'Kid Test', 'Engineering', 'lc-leo', '{employees}')"
        )
        await conn.execute(
            "INSERT INTO access_grants (run_id, requester_id, system, role) VALUES ('r1', 'lc-leo', 'Wiki', 'read')"
        )
        await conn.execute(
            "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, status, approver_id) VALUES "
            "('lk1', 'run-lc-1', 'lc-leo', 'Wiki', 'write', 'PENDING', 'carol')"
        )
    started = await operations.start(HELEN, LifecycleAsk("leaver", "lc-leo", reason="Last day is today"))
    request = client.started[0][1]
    assert started["kind"] == "leaver" and request.before.active is True
    assert await activities.disable_account(request) is False
    plan = await activities.plan_lifecycle(request)
    assert [revoke.system for revoke in plan.revokes] == ["Wiki"] and plan.reports == ["Kid Test"]
    assert await activities.cancel_requests(request) == ["run-lc-1"]
    handed = await activities.hand_over(request)
    assert handed["reports"] == ["lc-kid"] and handed["to"] == "carol"
    async with db.connection() as conn:
        await conn.execute("UPDATE access_grants SET revoked_at = now() WHERE requester_id = 'lc-leo'")
        active = await (await conn.execute("SELECT active FROM directory_users WHERE user_id = 'lc-leo'")).fetchone()
    removed = {plan.revokes[0].label: "REVOKED"}
    outcome = await activities.finish_lifecycle(LifecycleResult(request, plan, {}, removed, 1.0))
    assert (active, outcome["left"], outcome["status"]) == ((False,), 0, "COMPLETED")
