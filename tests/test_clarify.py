from agent import clarify
from common.models import ClarifyOption, DirectoryEntry, Resource

DAY = 86400
CAPS = {"read": 30 * DAY, "write": 7 * DAY}
CATALOG = [
    Resource("prod-db", "Production database", "database", "medium", ("production database", "prod db")),
    Resource(
        "payroll-db",
        "Payroll database",
        "database",
        "high",
        ("payroll",),
        read_audience=("dept:People",),
        write_audience=("dept:People",),
    ),
    Resource(
        "analytics-sandbox", "Analytics sandbox (BigQuery)", "database", "low", ("analytics",), auto_approve_read=True
    ),
    Resource("finance-ledger", "Finance ledger", "database", "high", ("ledger",), description="Booked transactions"),
    Resource("finance-reports", "Finance reports bucket", "file-share", "medium", ("finance reports",)),
    Resource("vpn", "Corporate VPN", "network", "medium", ("vpn", "remote access"), write_audience=("dept:IT",)),
    Resource("jira", "Jira", "saas", "low", ("jira",), auto_approve_read=True),
]
ALICE = DirectoryEntry("alice", "Alice Wong", "Engineer", "Engineering", "carol", ["employees"])
CAROL = DirectoryEntry("carol", "Carol Smith", "Manager", "Engineering", None, ["employees", "managers"])
PEOPLE = [
    ALICE,
    CAROL,
    DirectoryEntry("alan", "Alan Park", "Analyst", "Finance", "carol", ["employees"]),
]


def ids(resources: list[Resource]) -> list[str]:
    return [resource.resource_id for resource in resources]


def test_an_id_or_a_name_the_user_wrote_finds_one_resource() -> None:
    assert clarify.find_resources("prod-db", CATALOG) == (CATALOG[0], [CATALOG[0]])
    assert clarify.find_resources("the production database please", CATALOG)[0] == CATALOG[0]
    assert clarify.find_resources("finance rep", CATALOG)[0] == CATALOG[4]


def test_a_vague_name_returns_every_candidate_and_picks_none() -> None:
    found, candidates = clarify.find_resources("the database", CATALOG)
    assert found is None and ids(candidates) == ["prod-db", "payroll-db", "analytics-sandbox", "finance-ledger"]
    found, candidates = clarify.find_resources("finance", CATALOG)
    assert found is None and ids(candidates) == ["finance-ledger", "finance-reports"]


def test_a_single_loose_word_match_is_only_a_candidate() -> None:
    assert clarify.find_resources("the network drive", CATALOG) == (None, [CATALOG[5]])


def test_nothing_matches_an_unknown_or_empty_name() -> None:
    assert clarify.find_resources("the moon base", CATALOG) == (None, [])
    assert clarify.find_resources("  ", CATALOG) == (None, [])
    assert clarify.find_resources("access", CATALOG) == (None, [])


def test_people_are_found_by_id_name_or_part_of_a_name() -> None:
    assert clarify.find_people("alice", PEOPLE) == [ALICE]
    assert clarify.find_people("Carol Smith", PEOPLE) == [CAROL]
    assert [entry.user_id for entry in clarify.find_people("al", PEOPLE)] == ["alice", "alan"]
    assert clarify.find_people("zed", PEOPLE) == []


def test_resource_options_carry_the_risk_for_a_badge() -> None:
    assert clarify.resource_options([CATALOG[3]]) == [
        ClarifyOption("Finance ledger", "finance-ledger", "Booked transactions", "high")
    ]


def test_the_catalog_offers_what_the_person_may_ask_for_first() -> None:
    offered = clarify.catalog_choices(CATALOG, ALICE)
    assert ids(offered) == ["prod-db", "analytics-sandbox", "finance-ledger", "finance-reports", "vpn", "jira"]
    assert ids(clarify.catalog_choices(CATALOG[:2], DirectoryEntry("x", "X", department="Sales"))) == ["prod-db"]
    assert ids(clarify.catalog_choices([CATALOG[1]], ALICE)) == ["payroll-db"]
    assert len(clarify.catalog_choices(CATALOG * 2, ALICE)) == clarify.MAX_OPTIONS


def test_role_options_say_who_approves_and_for_how_long() -> None:
    options = clarify.role_options(CATALOG[2], ALICE, CAROL, CAPS)
    assert options == [
        ClarifyOption("Read", "read", "Pre-approved, up to 30 days"),
        ClarifyOption("Write", "write", "Carol Smith approves, up to 7 days"),
    ]
    high = clarify.role_options(CATALOG[3], ALICE, CAROL, CAPS)
    assert [option.detail for option in high] == [
        "A security lead approves, up to 30 days",
        "A security lead approves, up to 7 days",
    ]


def test_role_options_leave_out_a_role_the_person_cannot_ask_for() -> None:
    assert [option.value for option in clarify.role_options(CATALOG[5], ALICE, CAROL, CAPS)] == ["read"]
    assert [option.value for option in clarify.role_options(CATALOG[1], ALICE, None, CAPS)] == ["read", "write"]


def test_duration_options_stay_within_the_policy() -> None:
    assert clarify.duration_options(7 * DAY) == [
        ClarifyOption("1 hour", "3600"),
        ClarifyOption("1 day", str(DAY)),
        ClarifyOption("7 days", str(7 * DAY)),
    ]
    assert [option.label for option in clarify.duration_options(30 * DAY)] == ["1 hour", "1 day", "7 days", "30 days"]
    assert clarify.duration_options(3600) == [ClarifyOption("1 hour", "3600")]
    assert clarify.duration_options(1800) == [ClarifyOption("30 minutes", "1800")]


def test_durations_are_read_from_plain_words() -> None:
    assert clarify.lease_in("7 days") == 7 * DAY
    assert clarify.lease_in("for a week please") == 7 * DAY
    assert clarify.lease_in("2 hours") == 7200
    assert clarify.lease_in("one month") == 30 * DAY
    assert clarify.lease_in("today only") == DAY
    assert clarify.lease_in("as long as possible") is None


def test_a_request_is_justified_only_when_it_says_why() -> None:
    assert clarify.justified("I need read access to the production database for the billing migration")
    assert clarify.justified("Can I get the ledger because the auditors asked")
    assert not clarify.justified("I need read access to the production database")
    assert not clarify.justified("I need read access to the production database for 7 days")
    assert not clarify.justified("I need write access")


def test_cancelling_and_changing_the_subject_are_recognised() -> None:
    assert clarify.cancels("Never mind")
    assert clarify.cancels("cancel that")
    assert not clarify.cancels("Write")
    assert clarify.changes_subject("How do I reset my password?")
    assert clarify.changes_subject("actually tell me about the travel policy instead")
    assert not clarify.changes_subject("the big one")


def test_a_kind_names_the_choice_when_every_candidate_shares_it() -> None:
    assert clarify.noun(CATALOG[:4]) == "database"
    assert clarify.noun(CATALOG[3:5]) == "system"
    assert clarify.noun([Resource("x", "X", "mainframe", "low")]) == "system"


def test_a_plain_yes_is_recognised() -> None:
    assert clarify.affirms("Yes please")
    assert clarify.affirms("yep")
    assert not clarify.affirms("yesterday's report")
