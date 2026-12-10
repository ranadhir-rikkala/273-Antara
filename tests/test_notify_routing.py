from datetime import UTC, datetime

import pytest

from agent import services as agent_services
from api import services as api_services
from api.directory import services as directory_services
from common.models import ApprovalOpenRequest, DirectoryEntry, ToolCall, UserContext
from notify import routing
from notify.models import ChannelStatus, Notice, Person, Route
from tests.fakes import (
    FakeApprovalStore,
    FakeAudit,
    FakeDirectory,
    FakeNotifier,
    FakeResources,
    FakeRoleChanges,
)

NOW = datetime(2026, 12, 7, 14, 5, tzinfo=UTC)
DAVE = Person("dave", "Dave Okafor", "dave@northwind.example")
NOBODY = ChannelStatus()
EVERYTHING = ChannelStatus(
    slack_dm=True,
    teams_dm=True,
    email=True,
    webhook=True,
    slack_rooms=frozenset({"security", "ops"}),
    teams_rooms=frozenset({"security", "ops"}),
)


def notice(
    kind: str = "approval", title: str = "Alice asks for read access to VPN", link: str = "#approvals"
) -> Notice:
    return Notice(7, "dave", kind, title, "Routed to Dave.", link, NOW)


def channels(routes: list[Route]) -> list[tuple[str, str]]:
    return [(route.channel, route.target) for route in routes]


@pytest.mark.parametrize(
    ("kind", "title", "link", "category"),
    [
        ("approval", "Alice asks for read access to VPN", "#approvals", "approval_waiting"),
        ("approval", "Escalated: alice's read access to VPN", "#approvals", "security_escalation"),
        ("approval", "Your read access to Jira was approved", "#requests", "access_update"),
        ("role", "carol asks to add operators to Alice", "#people", "role_change"),
        ("incident", "VPN is down", "#operations", "incident"),
        ("access", "Your write access to Payroll database was removed", "#catalog", "access_update"),
        ("access_update", "Anything", "", "access_update"),
    ],
)
def test_each_kind_of_notice_falls_into_one_category(kind: str, title: str, link: str, category: str) -> None:
    assert routing.classify(notice(kind, title, link)).key == category


def test_notices_of_unknown_kinds_stay_in_the_app() -> None:
    assert routing.classify(notice("digest")) is None


async def test_the_notices_antara_already_writes_are_classified_by_what_they_mean() -> None:
    notifier, store, audit = FakeNotifier(), FakeApprovalStore(), FakeAudit()
    alice = UserContext("alice", ["employees"])
    vpn = ToolCall("request_access", {"system": "the production database", "role": "read", "reason": "close"})
    jira = ToolCall("request_access", {"system": "Jira", "role": "read", "reason": "close"})
    resources = FakeResources()
    opened = await agent_services.open_approval(
        ApprovalOpenRequest("r1:0", "r1", alice, vpn), store, audit, FakeDirectory(), resources, notifier
    )
    await agent_services.escalate_approval(opened, store, audit, notifier)
    await agent_services.expire_approval(opened, store, audit, notifier)
    policy = await agent_services.open_approval(
        ApprovalOpenRequest("r2:0", "r2", alice, jira), store, audit, FakeDirectory(), resources, notifier
    )
    await agent_services.apply_policy(policy, store, audit, notifier)
    outcome = api_services.DecisionOutcome("a1", "r1", False, "alice", "Payroll database", "write")
    people = FakeDirectory(
        (
            DirectoryEntry("alice", "Alice", manager_id="carol", groups=["employees"]),
            DirectoryEntry("carol", "Carol", groups=["employees", "managers"]),
            DirectoryEntry("dave", "Dave", groups=["employees", "security-leads"]),
        )
    )
    await api_services.announce_decision(outcome, UserContext("carol", ["managers"]), "", notifier, people)
    changes = FakeRoleChanges(people)
    change = await directory_services.request_role_change(
        UserContext("carol", ["managers"]), people, changes, notifier, "alice", ["operators"], [], "on call rota"
    )
    await directory_services.decide_role_change(
        UserContext("dave", ["security-leads"]), people, changes, notifier, change, True
    )
    found = [
        routing.classify(Notice(1, "x", kind, title, body, link, NOW)).key
        for _, kind, title, body, link in notifier.sent
    ]
    assert found == [
        "approval_waiting",
        "security_escalation",
        "access_update",
        "access_update",
        "access_update",
        "access_update",
        "role_change",
        "role_change",
    ]


def test_with_nothing_connected_an_approval_is_previewed_as_a_direct_message_and_an_email() -> None:
    routes = routing.route(notice(), routing.APPROVAL_WAITING, DAVE, {}, NOBODY)
    assert channels(routes) == [("preview", "dm:dave@northwind.example"), ("preview", "email:dave@northwind.example")]
    assert {route.dedupe_key for route in routes} == {"n:7"}
    assert [route.intent for route in routes] == ["dm", "email"]


def test_with_everything_connected_an_approval_reaches_only_the_approver() -> None:
    routes = routing.route(notice(), routing.APPROVAL_WAITING, DAVE, {}, EVERYTHING)
    assert channels(routes) == [
        ("slack", "dave@northwind.example"),
        ("teams", "dave@northwind.example"),
        ("email", "dave@northwind.example"),
    ]


def test_an_incident_reaches_the_ops_room_and_the_signed_webhook_once() -> None:
    routes = routing.route(notice("incident", "VPN is down", "#operations"), routing.INCIDENT, DAVE, {}, EVERYTHING)
    assert channels(routes) == [
        ("slack", "dave@northwind.example"),
        ("teams", "dave@northwind.example"),
        ("slack", "#ops"),
        ("teams", "#ops"),
        ("webhook", "events"),
    ]
    assert [route.dedupe_key[:2] for route in routes] == ["n:", "n:", "b:", "b:", "b:"]


@pytest.mark.parametrize(
    ("kind", "title", "link"),
    [
        ("access", "Your write access to Payroll database was removed", "#catalog"),
        ("approval", "Your read access to Jira was approved", "#requests"),
        ("role", "Alice: add operators was approved", "#people"),
        ("role", "carol asks to add operators to Alice", "#people"),
    ],
)
def test_access_and_role_details_reach_only_the_person_they_name(kind: str, title: str, link: str) -> None:
    held = notice(kind, title, link)
    routes = routing.route(held, routing.classify(held), DAVE, {}, EVERYTHING)
    assert channels(routes) == [("slack", "dave@northwind.example"), ("teams", "dave@northwind.example")]
    assert {route.intent for route in routes} == {"dm"}


def test_a_security_escalation_reaches_the_security_room_and_cannot_be_switched_off() -> None:
    off = {("security_escalation", "chat"): False, ("security_escalation", "email"): False}
    title = "Escalated: alice's read access to VPN"
    routes = routing.route(notice(title=title), routing.SECURITY_ESCALATION, DAVE, off, EVERYTHING)
    assert channels(routes)[:3] == [
        ("slack", "dave@northwind.example"),
        ("teams", "dave@northwind.example"),
        ("email", "dave@northwind.example"),
    ]
    assert channels(routes)[3:5] == [("slack", "#security"), ("teams", "#security")]


def test_a_person_can_switch_off_a_channel_for_a_kind_that_is_not_mandatory() -> None:
    off = {("approval_waiting", "email"): False}
    routes = routing.route(notice(), routing.APPROVAL_WAITING, DAVE, off, EVERYTHING)
    assert ("email", "dave@northwind.example") not in channels(routes)


def test_a_person_can_switch_on_email_where_it_is_off_by_default() -> None:
    on = {("access_update", "email"): True}
    title = "Your read access to Jira was approved"
    routes = routing.route(notice(title=title, link="#requests"), routing.ACCESS_UPDATE, DAVE, on, NOBODY)
    assert channels(routes) == [("preview", "dm:dave@northwind.example"), ("preview", "email:dave@northwind.example")]


def test_rooms_without_a_connected_chat_are_previewed_once() -> None:
    routes = routing.route(notice("incident", "VPN is down"), routing.INCIDENT, None, {}, NOBODY)
    assert channels(routes) == [("preview", "#ops")]
    assert routes[0].audience == "#ops"


def test_a_room_only_slack_reaches_goes_to_slack_alone() -> None:
    slack_ops = ChannelStatus(slack_rooms=frozenset({"ops"}))
    routes = routing.route(notice("incident", "VPN is down"), routing.INCIDENT, None, {}, slack_ops)
    assert channels(routes) == [("slack", "#ops")]


def test_people_who_left_or_have_no_address_get_nothing_personal() -> None:
    gone = Person("dave", "Dave", "dave@northwind.example", active=False)
    unknown = Person("zed", "Zed")
    outage = notice("incident", "VPN is down", "#operations")
    for person in (gone, unknown, None):
        assert routing.route(notice(), routing.APPROVAL_WAITING, person, {}, EVERYTHING) == []
        assert channels(routing.route(outage, routing.INCIDENT, person, {}, EVERYTHING)) == [
            ("slack", "#ops"),
            ("teams", "#ops"),
            ("webhook", "events"),
        ]


def test_one_broadcast_to_a_group_shares_a_key_so_the_room_hears_it_once() -> None:
    first = Notice(1, "dave", "approval", "Escalated: x", "body", "#approvals", NOW)
    second = Notice(2, "priya", "approval", "Escalated: x", "body", "#approvals", NOW)
    later = Notice(3, "dave", "approval", "Escalated: x", "body", "#approvals", NOW.replace(minute=6))
    assert routing.broadcast_key(first) == routing.broadcast_key(second) != routing.broadcast_key(later)
    assert routing.personal_key(first) != routing.personal_key(second)


def test_mandatory_channels_are_locked_and_the_rest_follow_their_defaults() -> None:
    assert routing.locked(routing.SECURITY_ESCALATION, "chat") is True
    assert routing.locked(routing.APPROVAL_WAITING, "chat") is False
    assert routing.wants(routing.INCIDENT, "email", {}) is False
    assert routing.wants(routing.INCIDENT, "chat", {("incident", "chat"): False}) is False


@pytest.mark.parametrize(
    ("channel", "status", "expected"),
    [
        ("slack", ChannelStatus(slack_dm=True), Route("slack", "erin@x", "k", "Erin", "dm")),
        (
            "slack",
            ChannelStatus(slack_rooms=frozenset({"ops", "security"})),
            Route("slack", "#ops", "k", "#ops", "room"),
        ),
        (
            "teams",
            ChannelStatus(teams_rooms=frozenset({"security"})),
            Route("teams", "#security", "k", "#security", "room"),
        ),
        ("teams", NOBODY, Route("preview", "dm:erin@x", "k", "Erin", "dm")),
        ("email", ChannelStatus(email=True), Route("email", "erin@x", "k", "Erin", "email")),
        ("email", NOBODY, Route("preview", "email:erin@x", "k", "Erin", "email")),
        ("webhook", ChannelStatus(webhook=True), Route("webhook", "events", "k", "webhook", "event")),
        ("webhook", NOBODY, Route("preview", "webhook", "k", "webhook", "event")),
        ("preview", EVERYTHING, Route("preview", "dm:erin@x", "k", "Erin", "dm")),
    ],
)
def test_a_connection_test_goes_to_the_tester_or_a_room_or_else_to_the_preview(
    channel: str, status: ChannelStatus, expected: Route
) -> None:
    assert routing.probe_route(channel, status, "erin@x", "Erin", "k") == expected


def test_an_sms_test_goes_to_the_phone_when_sms_is_connected_and_a_number_is_known() -> None:
    sent = routing.probe_route("sms", ChannelStatus(sms=True), "erin@x", "Erin", "k", "+14155550100")
    assert sent == Route("sms", "+14155550100", "k", "Erin", "sms")
    unknown = routing.probe_route("sms", ChannelStatus(sms=True), "erin@x", "Erin", "k")
    assert unknown == Route("preview", "sms:", "k", "Erin", "sms")
    offline = routing.probe_route("sms", NOBODY, "erin@x", "Erin", "k", "+14155550100")
    assert offline == Route("preview", "sms:+14155550100", "k", "Erin", "sms")


def test_channel_status_is_read_back_from_a_dispatcher_heartbeat() -> None:
    heartbeat = {
        "slack": {"configured": True, "dm": True, "rooms": ["ops"]},
        "teams": {"configured": True, "dm": False, "rooms": ["security", "ops"]},
        "email": {"configured": True},
        "sms": {"configured": True},
        "webhook": {"configured": False},
    }
    assert routing.status_from(heartbeat) == ChannelStatus(
        slack_dm=True,
        email=True,
        sms=True,
        slack_rooms=frozenset({"ops"}),
        teams_rooms=frozenset({"security", "ops"}),
    )
    assert routing.status_from({}) == NOBODY
