import pytest

from api.catalog import services
from common.models import UserContext
from tests.fakes import FakeDirectory, FakeResources

ALICE = UserContext("alice", ["employees"])
BOB = UserContext("bob", ["contractors"])
REASON = "  Sprint planning for the finance team  "


def by_id(view: dict) -> dict:
    return {item["resource_id"]: item for item in view["resources"]}


async def test_each_resource_says_who_would_approve_each_kind_of_access() -> None:
    view = await services.catalog_view(ALICE, FakeDirectory(), FakeResources())
    items = by_id(view)
    assert items["jira"]["paths"] == {"read": "Approved at once by policy", "write": "Carol, your manager, approves"}
    assert items["payroll-db"]["paths"]["read"] == "A security lead approves"
    assert items["prod-db"]["aliases"] == ["production database", "prod-db", "prod db"]
    assert view["can_request"] is True


async def test_someone_outside_the_directory_goes_to_any_manager_and_contractors_cannot_ask() -> None:
    view = await services.catalog_view(UserContext("zed", ["contractors"]), FakeDirectory(), FakeResources())
    assert by_id(view)["prod-db"]["paths"]["write"] == "Any manager approves"
    assert view["can_request"] is False


async def test_a_catalog_request_becomes_an_agent_run_with_the_tool_call_preset() -> None:
    run = await services.access_request(ALICE, FakeResources(), "payroll-db", "read", REASON)
    assert run.question == "Request read access to Payroll database"
    assert (run.user, run.preset.name, run.preset.requires_approval) == (ALICE, "request_access", True)
    assert run.preset.arguments == {
        "system": "Payroll database",
        "role": "read",
        "reason": "Sprint planning for the finance team",
    }


@pytest.mark.parametrize(
    ("user", "resource_id", "role", "reason", "error"),
    [
        (BOB, "jira", "read", REASON, services.CatalogForbiddenError),
        (ALICE, "coffee-machine", "read", REASON, services.CatalogNotFoundError),
        (ALICE, "jira", "admin", REASON, services.CatalogError),
        (ALICE, "jira", "read", "because", services.CatalogError),
    ],
)
async def test_bad_catalog_requests_are_refused(user, resource_id, role, reason, error) -> None:
    with pytest.raises(error):
        await services.access_request(user, FakeResources(), resource_id, role, reason)


GRANTS = [
    {"grant_id": "g-1", "requester_id": "alice", "system": "Finance ledger (BigQuery)", "connector": "bigquery"},
    {"grant_id": "g-2", "requester_id": "bob", "system": "Jira", "connector": None},
]


class FakeGrants:
    async def live_for(self, user_id: str) -> list[dict]:
        return [grant for grant in GRANTS if grant["requester_id"] == user_id]

    async def owner_of(self, grant_id: str) -> str | None:
        return next((grant["requester_id"] for grant in GRANTS if grant["grant_id"] == grant_id), None)


async def test_people_see_their_own_live_grants() -> None:
    assert [grant["grant_id"] for grant in await services.my_grants(ALICE, FakeGrants())] == ["g-1"]


@pytest.mark.parametrize(
    "user",
    [
        ALICE,
        UserContext("carol", ["managers"]),
        UserContext("priya", ["security-leads"]),
        UserContext("uma", ["auditors"]),
    ],
)
async def test_the_owner_managers_security_and_auditors_may_verify_a_grant(user: UserContext) -> None:
    await services.check_verify(user, FakeGrants(), "g-1")


async def test_others_may_not_verify_and_unknown_grants_are_not_found() -> None:
    with pytest.raises(services.CatalogForbiddenError):
        await services.check_verify(BOB, FakeGrants(), "g-1")
    with pytest.raises(services.CatalogNotFoundError):
        await services.check_verify(ALICE, FakeGrants(), "g-404")
