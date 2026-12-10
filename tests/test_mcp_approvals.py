from datetime import UTC, datetime, timedelta
from typing import Any

from api import services as desk
from api.approvals import services as approvals
from api.mcp import services
from common.models import UserContext
from tests.fakes import NORTHWIND, FakeDelegationBook, FakeDirectory, FakeNotifier

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ALICE = UserContext("alice", ["employees"])
CAROL = UserContext("carol", ["employees", "managers"])
JUN = UserContext("jun", ["employees", "managers"])


def access(approval_id: str, system: str, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "approval_id": approval_id,
        "system": system,
        "role": "read",
        "reason": "Quarter close",
        "status": status,
        "escalated": False,
        "decided_by": "carol",
        "decision_note": None,
        "created_at": NOW - timedelta(days=1),
        "decided_at": NOW - timedelta(hours=20),
        "expires_at": None,
        "revoked_at": None,
        **extra,
    }


class Log:
    async def tickets_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        return []

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        if requester_id != "alice":
            return []
        return [
            access("a-1", "Payroll", "COMPLETED", expires_at=NOW + timedelta(days=3)),
            access("a-2", "CRM", "DENIED", decision_note="Use the shared report"),
        ]

    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, Any]]:
        return []


class Approvals:
    def __init__(self) -> None:
        self.book = FakeDelegationBook()
        self.directory = FakeDirectory(NORTHWIND)
        self.notifier = FakeNotifier()

    async def people(self) -> list:
        return await self.directory.all()

    async def my_requests(self, actor: UserContext) -> list[dict[str, Any]]:
        return await desk.requests_for(actor, Log(), Log(), NOW)

    async def delegation(self, actor: UserContext) -> dict[str, Any]:
        return await approvals.delegation_view(actor, self.book, self.directory)

    async def hand_over(self, actor: UserContext, delegate_id: str, days: int, reason: str) -> dict[str, Any]:
        return await approvals.hand_over(actor, self.book, self.directory, self.notifier, delegate_id, days, reason)

    async def end_hand_over(self, actor: UserContext) -> bool:
        return await approvals.end_hand_over(actor, self.book)


async def call(name: str, arguments: dict, actor: UserContext, ops: Any = None) -> dict:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops or Approvals()))["result"]


def text(result: dict) -> str:
    return result["content"][0]["text"]


async def test_approval_history_shows_each_decision_and_what_is_still_active() -> None:
    assert text(await call("approval_history", {}, ALICE)) == (
        "2 access requests:\n"
        "- Read access to Payroll: Active until 2026-12-12\n"
        "- Read access to CRM: Denied by carol. Note: Use the shared report"
    )
    assert text(await call("approval_history", {}, CAROL)) == "You have not asked for any access."


async def test_an_approver_hands_over_and_takes_back_their_approvals() -> None:
    ops = Approvals()
    assert text(await call("get_delegation", {}, CAROL, ops)) == "You have not handed your approvals to anyone."
    handed = await call("delegate_approvals", {"person": "Jun", "days": "3", "reason": "Annual leave"}, CAROL, ops)
    assert text(handed) == "Your approvals go to Jun Park for 3 days. end_delegation takes them back sooner."
    assert ops.notifier.sent[0][0] == ("jun",)
    assert text(await call("get_delegation", {}, CAROL, ops)) == "Your approvals go to Jun Park until 2026-12-12."
    assert text(await call("get_delegation", {}, JUN, ops)) == (
        "You have not handed your approvals to anyone. You hold Carol Smith's approvals."
    )
    assert text(await call("end_delegation", {}, CAROL, ops)) == "Your approvals come back to you now."
    assert text(await call("end_delegation", {}, CAROL, ops)) == "You had not handed your approvals to anyone."


async def test_only_approvers_hand_over_and_only_to_a_peer() -> None:
    refused = await call("delegate_approvals", {"person": "jun", "days": 2}, ALICE)
    assert (refused["isError"], text(refused)) == (True, "Only approvers can hand over their approvals")
    wrong = await call("delegate_approvals", {"person": "alice", "days": 2}, CAROL)
    assert text(wrong) == "Alice Wong cannot approve the requests you approve"
    long = await call("delegate_approvals", {"person": "jun", "days": 45}, CAROL)
    assert text(long) == "Hand over for 1 to 30 days"
    vague = await call("delegate_approvals", {"person": "jun", "days": "a week"}, CAROL)
    assert text(vague) == "For how many days? Give a whole number from 1 to 30."
    missing = await call("delegate_approvals", {"person": "jun"}, CAROL)
    assert text(missing) == "Before I do that I need: days (how many days, 1 to 30)."


async def test_a_test_account_cannot_hand_its_approvals_to_a_real_person() -> None:
    ops = Approvals()
    tester = UserContext("eval-manager", ["employees", "managers"])
    refused = await call("delegate_approvals", {"person": "carol", "days": 2}, tester, ops)
    assert (refused["isError"], text(refused)) == (
        True,
        "Test accounts and real people cannot hand approvals to each other",
    )
    assert ops.notifier.sent == []
