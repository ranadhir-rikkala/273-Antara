import pytest

from api.access import services
from common.models import DirectoryEntry, Resource, UserContext
from tests.fakes import FakeAccessGrants, FakeDirectory, FakeResources

PEOPLE = (
    DirectoryEntry("maya", "Maya Chen", "CEO", "Executive", None, ["employees", "executives"]),
    DirectoryEntry("dave", "Dave Okafor", "CISO", "Security", "maya", ["employees", "security-leads"]),
    DirectoryEntry("carol", "Carol Smith", "Engineering manager", "Engineering", "maya", ["employees", "managers"]),
    DirectoryEntry(
        "alice",
        "Alice Wong",
        "Engineer",
        "Engineering",
        "carol",
        ["employees"],
        cloud_principal="persona-alice@demo.iam.gserviceaccount.com",
    ),
    DirectoryEntry("leo", "Leo Martin", "Engineer", "Engineering", "carol", ["employees"]),
    DirectoryEntry("frank", "Frank Moore", "Analyst", "Finance", "grace", ["employees"]),
    DirectoryEntry("grace", "Grace Liu", "Controller", "Finance", "maya", ["employees", "managers"]),
    DirectoryEntry("uma", "Uma Rao", "Counsel", "Executive", "maya", ["employees", "auditors"]),
    DirectoryEntry("kim", "Kim Lee", "Service desk agent", "IT", "maya", ["employees", "service-desk"]),
    DirectoryEntry("sofia", "Sofia Rossi", "VP Sales", "Sales", "maya", ["employees", "managers"]),
)
RESOURCES = (
    Resource(
        "finance-reports",
        "Finance reports bucket",
        "storage",
        "medium",
        connector="gcs",
        locator="demo-finance-reports",
        owner_group="",
        owner_id="grace",
    ),
    Resource(
        "finance-ledger",
        "Finance ledger",
        "data",
        "high",
        connector="bigquery",
        locator="demo/finance_ledger/transactions",
        owner_group="security-leads",
    ),
    Resource(
        "vm-build-runner",
        "VM build-runner-01",
        "compute",
        "medium",
        connector="compute",
        locator="demo/us-central1-a/build-runner-01",
    ),
    Resource(
        "payments-events",
        "Payments events",
        "messaging",
        "medium",
        connector="pubsub",
        locator="projects/demo/topics/pay",
    ),
    Resource("gke-antara", "Kubernetes namespace antara", "kubernetes", "medium", connector="kubernetes"),
    Resource("jira", "Jira", "saas", "low"),
)
GRANTS = (
    {
        "grant_id": "g-alice-reports",
        "requester_id": "alice",
        "system": "Finance reports bucket",
        "role": "read",
        "connector": "gcs",
        "binding": "roles/storage.objectViewer on demo-finance-reports",
        "principal": "persona-alice@demo.iam.gserviceaccount.com",
        "granted_at": "2026-12-08T03:00:00+00:00",
        "expires_at": "2026-12-08T05:00:00+00:00",
        "revoked_at": None,
    },
    {
        "grant_id": "g-alice-old",
        "requester_id": "alice",
        "system": "AWS sandbox account",
        "role": "write",
        "connector": None,
        "binding": None,
        "principal": None,
        "granted_at": "2026-12-08T02:00:00+00:00",
        "expires_at": None,
        "revoked_at": None,
    },
    {
        "grant_id": "g-frank-ledger",
        "requester_id": "frank",
        "system": "Finance ledger",
        "role": "read",
        "connector": "bigquery",
        "binding": "READER on finance_ledger",
        "principal": "persona-frank@demo.iam.gserviceaccount.com",
        "granted_at": "2026-12-08T03:10:00+00:00",
        "expires_at": "2026-12-08T04:10:00+00:00",
        "revoked_at": None,
    },
    {
        "grant_id": "g-leo-ended",
        "requester_id": "leo",
        "system": "Finance reports bucket",
        "role": "write",
        "connector": "gcs",
        "binding": "roles/storage.objectAdmin on demo-finance-reports",
        "principal": "persona-leo@demo.iam.gserviceaccount.com",
        "granted_at": "2026-12-08T01:00:00+00:00",
        "expires_at": "2026-12-08T02:00:00+00:00",
        "revoked_at": "2026-12-08T02:00:01+00:00",
    },
)
ALICE = UserContext("alice", ["employees"])
LEO = UserContext("leo", ["employees"])
CAROL = UserContext("carol", ["employees", "managers"])
GRACE = UserContext("grace", ["employees", "managers"])
DAVE = UserContext("dave", ["employees", "security-leads"])
MAYA = UserContext("maya", ["employees", "executives"])
UMA = UserContext("uma", ["employees", "auditors"])
KIM = UserContext("kim", ["employees", "service-desk"])
SOFIA = UserContext("sofia", ["employees", "managers"])
REASON = "Quarter close needs the ledger"


def ports() -> tuple[FakeDirectory, FakeResources, FakeAccessGrants]:
    return FakeDirectory(PEOPLE), FakeResources(RESOURCES), FakeAccessGrants(GRANTS)


async def person(actor: UserContext, person_id: str) -> dict:
    return await services.person_access(actor, person_id, *ports())


async def test_a_person_sees_their_own_live_access_with_the_real_system_behind_it() -> None:
    view = await person(ALICE, "alice")
    assert view["person"] == {
        "user_id": "alice",
        "display_name": "Alice Wong",
        "title": "Engineer",
        "department": "Engineering",
        "manager": "Carol Smith",
        "cloud_principal": "persona-alice@demo.iam.gserviceaccount.com",
    }
    reports, old = view["grants"]
    assert (reports["resource_id"], reports["kind"], reports["risk"], reports["live_system"]) == (
        "finance-reports",
        "storage",
        "medium",
        True,
    )
    assert reports["console_url"] == (
        "https://console.cloud.google.com/storage/browser/demo-finance-reports;tab=permissions"
    )
    assert (old["resource_id"], old["live_system"], old["console_url"]) == (None, False, "")
    assert view["can_change"] is False


async def test_managers_up_the_chain_and_overseers_see_a_persons_access_but_peers_do_not() -> None:
    assert (await person(CAROL, "alice"))["can_change"] is True
    assert (await person(MAYA, "alice"))["can_change"] is True
    assert (await person(DAVE, "alice"))["can_change"] is True
    assert (await person(UMA, "alice"))["can_change"] is False
    with pytest.raises(services.AccessForbiddenError, match="your own access"):
        await person(LEO, "alice")
    with pytest.raises(services.AccessForbiddenError):
        await person(GRACE, "alice")
    with pytest.raises(services.AccessNotFoundError):
        await person(DAVE, "nobody")


def test_each_cloud_resource_links_to_its_permissions_page_in_the_console() -> None:
    urls = {resource.resource_id: services.console_url(resource) for resource in RESOURCES}
    assert urls["finance-ledger"] == (
        "https://console.cloud.google.com/bigquery?project=demo&ws=!1m5!1m4!4m3!1sdemo!2sfinance_ledger!3stransactions"
    )
    assert urls["vm-build-runner"] == (
        "https://console.cloud.google.com/compute/instancesDetail/zones/us-central1-a/instances/build-runner-01"
        "?project=demo&tab=permissions"
    )
    assert urls["payments-events"] == "https://console.cloud.google.com/cloudpubsub/topic/detail/pay?project=demo"
    assert urls["gke-antara"] == urls["jira"] == ""


async def test_the_owner_group_and_overseers_see_every_holder_of_a_resource() -> None:
    view = await services.resource_access(DAVE, "finance-ledger", *ports())
    assert view["resource"]["console_url"].startswith("https://console.cloud.google.com/bigquery")
    assert [(h["requester_id"], h["display_name"], h["role"]) for h in view["holders"]] == [
        ("frank", "Frank Moore", "read")
    ]
    assert view["can_change"] is True
    assert [
        h["requester_id"] for h in (await services.resource_access(UMA, "finance-ledger", *ports()))["holders"]
    ] == ["frank"]


async def test_a_manager_sees_only_their_own_peoples_holdings_on_a_resource_they_do_not_own() -> None:
    view = await services.resource_access(CAROL, "finance-ledger", *ports())
    assert (view["holders"], view["can_change"]) == ([], False)
    mine = await services.resource_access(CAROL, "finance-reports", *ports())
    assert [h["requester_id"] for h in mine["holders"]] == ["alice"]
    assert mine["can_change"] is True
    with pytest.raises(services.AccessForbiddenError):
        await services.resource_access(ALICE, "finance-reports", *ports())
    with pytest.raises(services.AccessNotFoundError):
        await services.resource_access(DAVE, "nothing", *ports())


async def test_the_holder_their_managers_a_security_lead_and_the_owners_can_remove_live_access() -> None:
    for actor in (ALICE, CAROL, MAYA, DAVE):
        grant = await services.revocation(actor, "g-alice-reports", " No longer needed ", *ports())
        assert (grant["requester_id"], grant["resource_id"]) == ("alice", "finance-reports")
    assert (await services.revocation(GRACE, "g-frank-ledger", REASON, *ports()))["requester_id"] == "frank"
    with pytest.raises(services.AccessForbiddenError, match="cannot remove"):
        await services.revocation(LEO, "g-alice-reports", REASON, *ports())
    with pytest.raises(services.AccessForbiddenError):
        await services.revocation(UMA, "g-alice-reports", REASON, *ports())


async def test_removing_access_needs_a_reason_and_live_access() -> None:
    with pytest.raises(services.AccessError, match="why"):
        await services.revocation(CAROL, "g-alice-reports", " ok ", *ports())
    with pytest.raises(services.AccessError, match="already ended"):
        await services.revocation(DAVE, "g-leo-ended", REASON, *ports())
    with pytest.raises(services.AccessNotFoundError):
        await services.revocation(DAVE, "g-none", REASON, *ports())


async def test_a_manager_or_security_lead_can_request_access_on_someones_behalf() -> None:
    people, resources, _ = ports()
    run = await services.on_behalf(CAROL, "alice", "finance-ledger", "read", REASON, people, resources)
    assert run.user == UserContext("alice", ["employees"])
    assert run.preset.arguments == {
        "system": "Finance ledger",
        "role": "read",
        "reason": "Quarter close needs the ledger (asked by Carol Smith)",
    }
    assert (await services.on_behalf(DAVE, "frank", "jira", "read", REASON, people, resources)).user.user_id == "frank"
    mine = await services.on_behalf(ALICE, "alice", "jira", "write", REASON, people, resources)
    assert (mine.user, mine.preset.arguments["reason"]) == (ALICE, REASON)
    with pytest.raises(services.AccessForbiddenError, match="manager"):
        await services.on_behalf(LEO, "alice", "jira", "read", REASON, people, resources)
    with pytest.raises(services.AccessNotFoundError):
        await services.on_behalf(DAVE, "nobody", "jira", "read", REASON, people, resources)


async def test_changing_a_role_asks_for_the_new_role_and_keeps_the_old_grant_until_then() -> None:
    run, old = await services.change(CAROL, "g-alice-reports", "write", REASON, *ports())
    assert (run.user.user_id, run.preset.arguments["role"], run.preset.arguments["system"]) == (
        "alice",
        "write",
        "Finance reports bucket",
    )
    assert old["grant_id"] == "g-alice-reports"
    with pytest.raises(services.AccessError, match="already has read"):
        await services.change(CAROL, "g-alice-reports", "read", REASON, *ports())
    with pytest.raises(services.AccessError, match="not in the catalog"):
        await services.change(DAVE, "g-alice-old", "read", REASON, *ports())


def test_after_starting_a_request_the_caller_approves_it_only_when_it_was_routed_to_them() -> None:
    pending = {"status": "PENDING", "requester_id": "alice", "approver_id": "carol", "approver_group": "managers"}
    assert services.settlement(CAROL, pending) == "decide"
    assert services.settlement(GRACE, pending) == "pending"
    assert services.settlement(ALICE, pending) == "pending"
    assert services.settlement(CAROL, {**pending, "status": "APPROVED"}) == "approved"
    assert services.settlement(CAROL, {**pending, "status": "GRANTED"}) == "approved"
    assert services.settlement(CAROL, {**pending, "status": "DENIED"}) == "denied"
    assert services.settlement(CAROL, None) == "started"


async def test_owning_a_resource_means_being_its_named_owner_not_just_any_manager() -> None:
    assert (await services.revocation(GRACE, "g-alice-reports", REASON, *ports()))["requester_id"] == "alice"
    owner_view = await services.resource_access(GRACE, "finance-reports", *ports())
    assert ([h["requester_id"] for h in owner_view["holders"]], owner_view["can_change"]) == (["alice"], True)
    with pytest.raises(services.AccessForbiddenError):
        await services.revocation(SOFIA, "g-alice-reports", REASON, *ports())
    stranger = await services.resource_access(SOFIA, "finance-reports", *ports())
    assert (stranger["holders"], stranger["can_change"]) == ([], False)


async def test_the_service_desk_files_requests_for_people_and_sees_their_access_but_changes_nothing() -> None:
    people, resources, grants = ports()
    run = await services.on_behalf(KIM, "alice", "jira", "read", "Locked out of the sprint board", people, resources)
    assert (run.user.user_id, run.preset.arguments["reason"]) == (
        "alice",
        "Locked out of the sprint board (asked by Kim Lee)",
    )
    view = await services.person_access(KIM, "alice", people, resources, grants)
    assert (len(view["grants"]), view["can_change"]) == (2, False)
    with pytest.raises(services.AccessForbiddenError):
        await services.revocation(KIM, "g-alice-reports", REASON, people, resources, grants)
    with pytest.raises(services.AccessForbiddenError):
        await services.change(KIM, "g-alice-reports", "write", REASON, people, resources, grants)
    with pytest.raises(services.AccessForbiddenError):
        await services.resource_access(KIM, "finance-reports", people, resources, grants)


async def test_verifying_a_grant_follows_the_same_rules_as_seeing_it() -> None:
    for actor in (ALICE, CAROL, MAYA, DAVE, UMA, GRACE):
        assert (await services.verification(actor, "g-alice-reports", *ports()))["grant_id"] == "g-alice-reports"
    for actor in (LEO, SOFIA, KIM):
        with pytest.raises(services.AccessForbiddenError):
            await services.verification(actor, "g-alice-reports", *ports())
    with pytest.raises(services.AccessNotFoundError):
        await services.verification(DAVE, "g-none", *ports())
