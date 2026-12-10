import pytest

from agent import routing
from common.models import BirthrightPolicy, DirectoryEntry, Resource

PROD_DB = Resource(
    "prod-db", "Production database", "database", "medium", ("production database", "prod-db", "prod db")
)
PAYROLL = Resource("payroll-db", "Payroll database", "database", "high", ("payroll", "salary database"))
JIRA = Resource("jira", "Jira", "saas", "low", ("jira",), auto_approve_read=True)
JENKINS = Resource("jenkins", "Jenkins", "saas", "low", ("jenkins",))
CATALOG = (PROD_DB, PAYROLL, JIRA, JENKINS)
ALICE = DirectoryEntry("alice", "Alice", "Analyst", "Finance", "carol", ["employees"])
CAROL = DirectoryEntry("carol", "Carol", "IT manager", "IT", "dave", ["employees", "managers"])


@pytest.mark.parametrize(
    ("system", "expected"),
    [
        ("the production database", "prod-db"),
        ("PROD-DB", "prod-db"),
        ("Payroll", "payroll-db"),
        ("Jira admin console", "jira"),
        ("jira", "jira"),
        ("the coffee machine", None),
        ("", None),
    ],
)
def test_a_request_is_matched_to_the_catalog(system: str, expected: str | None) -> None:
    match = routing.match_resource(system, CATALOG)
    assert (match.resource_id if match else None) == expected


def test_the_longest_alias_wins() -> None:
    generic = Resource("db", "Any database", "database", "low", ("database",))
    assert routing.match_resource("the production database", (generic, PROD_DB)).resource_id == "prod-db"


def test_low_risk_read_access_that_policy_allows_is_approved_automatically() -> None:
    route = routing.route_access(ALICE, CAROL, JIRA, "read")
    assert (route.auto_approve, route.approver_group, route.approver_id, route.risk) == (True, "policy", None, "low")
    assert "pre-approved" in route.note


def test_write_access_to_the_same_system_still_goes_to_the_manager() -> None:
    route = routing.route_access(ALICE, CAROL, JIRA, "write")
    assert (route.auto_approve, route.approver_id) == (False, "carol")


def test_a_high_risk_system_goes_straight_to_the_security_leads() -> None:
    route = routing.route_access(ALICE, CAROL, PAYROLL, "read")
    assert (route.approver_group, route.approver_id, route.risk, route.resource_id) == (
        "security-leads",
        None,
        "high",
        "payroll-db",
    )


def test_everything_else_goes_to_the_requesters_own_manager() -> None:
    route = routing.route_access(ALICE, CAROL, PROD_DB, "write")
    assert (route.approver_group, route.approver_id, route.risk) == ("managers", "carol", "medium")
    assert "Carol" in route.note and "Alice" in route.note


@pytest.mark.parametrize(
    "manager",
    [
        None,
        DirectoryEntry("carol", "Carol", groups=["employees"]),
        DirectoryEntry("carol", "Carol", groups=["managers"], active=False),
    ],
)
def test_without_a_manager_who_can_decide_a_security_lead_does_never_any_manager(
    manager: DirectoryEntry | None,
) -> None:
    route = routing.route_access(ALICE, manager, None, "read")
    assert (route.approver_group, route.approver_id, route.risk, route.resource_id) == (
        "security-leads",
        None,
        "medium",
        None,
    )
    assert route.note == "Alice has no manager who can approve, so a security lead decides."


def test_nobody_is_routed_to_approve_their_own_request() -> None:
    selfish = DirectoryEntry("carol", "Carol", manager_id="carol", groups=["managers"])
    route = routing.route_access(selfish, selfish, PROD_DB, "read")
    assert (route.approver_id, route.approver_group) == (None, "security-leads")


def test_an_unknown_requester_goes_to_a_security_lead() -> None:
    assert routing.route_access(None, None, PROD_DB, "read").approver_group == "security-leads"


LEDGER = Resource(
    "finance-ledger",
    "Finance ledger",
    "data",
    "high",
    read_audience=("dept:Finance", "group:auditors"),
    write_audience=("dept:Finance",),
)
CLUSTER = Resource("gke-antara", "Kubernetes", "kubernetes", "medium", write_audience=("group:operators",))
LOCKED = Resource("hsm", "HSM", "security", "high", read_audience=(), write_audience=())
KIM = DirectoryEntry("kim", "Kim", "Service desk agent", "IT", "tom", ["employees", "service-desk"])
UMA = DirectoryEntry("uma", "Uma", "Counsel", "Executive", "maya", ["employees", "auditors"])
OMAR = DirectoryEntry("omar", "Omar", "SRE", "Engineering", "carol", ["employees", "operators"])


@pytest.mark.parametrize(
    ("person", "resource", "role", "allowed"),
    [
        (ALICE, LEDGER, "read", True),
        (ALICE, LEDGER, "write", True),
        (KIM, LEDGER, "read", False),
        (UMA, LEDGER, "read", True),
        (UMA, LEDGER, "write", False),
        (KIM, CLUSTER, "read", True),
        (KIM, CLUSTER, "write", False),
        (OMAR, CLUSTER, "write", True),
        (OMAR, LOCKED, "read", False),
        (None, CLUSTER, "read", True),
        (None, LEDGER, "read", False),
    ],
)
def test_only_the_audience_a_resource_names_may_ask_for_it(
    person: DirectoryEntry | None, resource: Resource, role: str, allowed: bool
) -> None:
    assert routing.eligible(person, resource, role) is allowed


def test_the_audience_reads_as_plain_words() -> None:
    assert routing.audience(LEDGER, "read") == "the Finance department and auditors"
    assert routing.audience(CLUSTER, "write") == "operators"
    assert routing.audience(CLUSTER, "read") == "everyone"
    assert routing.audience(LOCKED, "write") == "nobody by request"
    assert routing.eligible_roles(ALICE, LEDGER) == ["read", "write"]
    assert routing.eligible_roles(KIM, CLUSTER) == ["read"]


FINANCE_READS = BirthrightPolicy("finance-reads", "prod-db", "read", department="Finance", description="Books")
WIKI = BirthrightPolicy("wiki", "jira", "read", group="employees")
MANAGERS_PAYROLL = BirthrightPolicy("payroll", "payroll-db", "read", department="Finance", group="managers")
POLICIES = (FINANCE_READS, WIKI, MANAGERS_PAYROLL)


def test_birthrights_match_the_department_and_the_group_a_person_is_in() -> None:
    assert routing.birthrights_for(ALICE, POLICIES) == [FINANCE_READS, WIKI]
    assert routing.birthrights_for(CAROL, POLICIES) == [WIKI]
    finance_manager = DirectoryEntry("grace", "Grace", "Controller", "Finance", None, ["employees", "managers"])
    assert routing.birthrights_for(finance_manager, POLICIES) == list(POLICIES)


def test_nobody_inactive_or_unknown_has_a_birthright() -> None:
    gone = DirectoryEntry("leo", "Leo", "Engineer", "Finance", None, ["employees"], active=False)
    assert routing.birthrights_for(gone, POLICIES) == routing.birthrights_for(None, POLICIES) == []


def test_a_birthright_is_found_for_one_resource_and_role() -> None:
    assert routing.birthright(ALICE, PROD_DB, "read", POLICIES) == FINANCE_READS
    assert routing.birthright(ALICE, PROD_DB, "write", POLICIES) is None
    assert routing.birthright(ALICE, None, "read", POLICIES) is None


def test_a_birthright_is_approved_by_policy_whatever_the_risk() -> None:
    route = routing.route_access(ALICE, CAROL, PAYROLL, "read", MANAGERS_PAYROLL)
    assert (route.auto_approve, route.approver_group, route.approver_id, route.risk) == (True, "policy", None, "high")
    assert route.note == "Birthright access for the Finance department's managers, granted by policy."


def test_a_birthright_reason_names_who_it_is_for() -> None:
    assert routing.birthright_reason(FINANCE_READS) == "Birthright access for the Finance department: Books"
    assert routing.birthright_reason(WIKI) == "Birthright access for employees"
