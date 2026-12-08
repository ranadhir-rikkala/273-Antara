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
