import pytest

from api.catalog import services
from common.models import PendingAccess, Resource, UserContext
from tests.fakes import DEMO_RESOURCES, FakeDirectory, FakePendingRequests, FakeResources

ALICE = UserContext("alice", ["employees"])
BOB = UserContext("bob", ["contractors"])
REASON = "  Sprint planning for the finance team  "


def by_id(view: dict) -> dict:
    return {item["resource_id"]: item for item in view["resources"]}


async def test_each_resource_says_who_would_approve_each_kind_of_access() -> None:
    view = await services.catalog_view(ALICE, FakeDirectory(), FakeResources())
    items = by_id(view)
    assert items["jira"]["paths"] == {"read": "Approved at once by policy", "write": "Carol, your manager, approves"}
    assert items["payroll-db"]["paths"]["read"] == "Carol, your manager, then a security lead approve in that order"
    assert items["prod-db"]["aliases"] == ["production database", "prod-db", "prod db"]
    assert view["can_request"] is True


async def test_a_high_risk_resource_with_an_owner_names_the_manager_then_the_owner() -> None:
    owned = Resource("payroll-db", "Payroll database", "database", "high", ("payroll",), owner_id="dave")
    view = await services.catalog_view(ALICE, FakeDirectory(), FakeResources([owned]))
    assert (
        by_id(view)["payroll-db"]["paths"]["read"] == "Carol, your manager, then Dave, the owner, approve in that order"
    )


async def test_an_unavailable_manager_passes_the_path_up_the_line() -> None:
    directory = FakeDirectory()
    directory.entries["carol"].active = False
    view = await services.catalog_view(ALICE, directory, FakeResources())
    assert by_id(view)["prod-db"]["paths"]["write"] == "Dave approves"


async def test_someone_without_a_manager_goes_to_a_security_lead_and_contractors_cannot_ask() -> None:
    view = await services.catalog_view(UserContext("zed", ["contractors"]), FakeDirectory(), FakeResources())
    assert by_id(view)["prod-db"]["paths"]["write"] == "A security lead approves"
    assert view["can_request"] is False


async def test_a_catalog_request_becomes_an_agent_run_with_the_tool_call_preset() -> None:
    run = await services.access_request(ALICE, FakeDirectory(), FakeResources(), "payroll-db", "read", REASON)
    assert run.question == "Request read access to Payroll database"
    assert (run.user, run.preset.name, run.preset.requires_approval) == (ALICE, "request_access", True)
    assert run.preset.arguments == {
        "system": "Payroll database",
        "role": "read",
        "reason": "Sprint planning for the finance team",
    }


async def test_a_catalog_request_already_waiting_is_not_opened_twice() -> None:
    pending = FakePendingRequests(
        {("alice", "payroll-db", "read"): PendingAccess("abcdef12-0000", None, "security-leads")}
    )
    with pytest.raises(services.CatalogDuplicateError) as raised:
        await services.access_request(
            ALICE, FakeDirectory(), FakeResources(), "payroll-db", "read", REASON, None, pending
        )
    assert str(raised.value) == (
        "You already asked for read access to Payroll database; it's waiting on the security leads. "
        "See request [abcdef12](#requests)."
    )
    assert raised.value.approval_id == "abcdef12-0000"
    run = await services.access_request(
        ALICE, FakeDirectory(), FakeResources(), "prod-db", "read", REASON, None, pending
    )
    assert run.preset.arguments["system"] == "Production database"


LEDGER = Resource(
    "finance-ledger",
    "Finance ledger",
    "data",
    "high",
    owner_id="dave",
    read_audience=("dept:Finance",),
    write_audience=("dept:Finance",),
)
CLUSTER = Resource("gke-antara", "Kubernetes", "kubernetes", "medium", write_audience=("group:operators",))
ERIN = UserContext("erin", ["employees", "operators"])


async def test_people_only_see_and_ask_for_what_their_department_or_role_may_request() -> None:
    resources = FakeResources([*DEMO_RESOURCES, LEDGER, CLUSTER])
    erin = by_id(await services.catalog_view(ERIN, FakeDirectory(), resources))
    assert "finance-ledger" not in erin
    assert (erin["gke-antara"]["eligible_roles"], erin["jira"]["eligible_roles"]) == (
        ["read", "write"],
        ["read", "write"],
    )
    alice = by_id(await services.catalog_view(ALICE, FakeDirectory(), resources))
    assert alice["finance-ledger"]["eligible_roles"] == ["read", "write"]
    assert alice["finance-ledger"]["audience"] == {"read": "the Finance department", "write": "the Finance department"}
    assert alice["gke-antara"]["eligible_roles"] == ["read"]
    assert alice["finance-ledger"]["owner"] == "Dave"
    with pytest.raises(services.CatalogForbiddenError, match="is for the Finance department. Ask Dave"):
        await services.access_request(ERIN, FakeDirectory(), resources, "finance-ledger", "read", REASON)
    with pytest.raises(services.CatalogForbiddenError, match="is for operators. Ask its owner"):
        await services.access_request(ALICE, FakeDirectory(), resources, "gke-antara", "write", REASON)


async def test_each_role_offers_the_lease_lengths_its_cap_allows() -> None:
    caps = {"read": 30 * 86400, "write": 7 * 86400}
    view = await services.catalog_view(ALICE, FakeDirectory(), FakeResources(), caps)
    durations = by_id(view)["jira"]["durations"]
    assert [choice["seconds"] for choice in durations["read"]] == [3600, 86400, 7 * 86400, 30 * 86400]
    assert durations["write"][-1] == {"label": "7 days", "seconds": 7 * 86400}
    assert "durations" not in by_id(await services.catalog_view(ALICE, FakeDirectory(), FakeResources()))["jira"]


async def test_a_catalog_request_carries_the_lease_the_requester_picked() -> None:
    run = await services.access_request(
        ALICE, FakeDirectory(), FakeResources(), "payroll-db", "read", REASON, lease_seconds=7 * 86400
    )
    assert run.preset.arguments["lease_seconds"] == 7 * 86400
    with pytest.raises(services.CatalogError, match="lease"):
        await services.access_request(ALICE, FakeDirectory(), FakeResources(), "payroll-db", "read", REASON, 0)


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
        await services.access_request(user, FakeDirectory(), FakeResources(), resource_id, role, reason)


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
    [ALICE, UserContext("priya", ["security-leads"]), UserContext("uma", ["auditors"])],
)
async def test_the_holder_security_and_auditors_may_verify_a_grant_here(user: UserContext) -> None:
    await services.check_verify(user, FakeGrants(), "g-1")


async def test_others_may_not_verify_and_unknown_grants_are_not_found() -> None:
    with pytest.raises(services.CatalogForbiddenError):
        await services.check_verify(BOB, FakeGrants(), "g-1")
    with pytest.raises(services.CatalogForbiddenError):
        await services.check_verify(UserContext("sofia", ["managers"]), FakeGrants(), "g-1")
    with pytest.raises(services.CatalogNotFoundError):
        await services.check_verify(ALICE, FakeGrants(), "g-404")
