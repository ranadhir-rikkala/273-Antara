import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from notify.models import (
    CHAT,
    EMAIL,
    PREVIEW,
    SLACK,
    SMS,
    TEAMS,
    WEBHOOK,
    Category,
    ChannelStatus,
    Notice,
    Person,
    Preferences,
    Route,
)

APPROVAL_KIND = "approval"
APPROVALS_LINK = "#approvals"
ESCALATED = "Escalated"
WEBHOOK_TARGET = "events"

APPROVAL_WAITING = Category(
    "approval_waiting",
    "Approval waiting for you",
    "Someone asked for access and you are the one who decides",
    True,
    True,
    audience=("managers", "security-leads", "executives", "operators", "people-ops"),
)
SECURITY_ESCALATION = Category(
    "security_escalation",
    "Security escalation",
    "A request nobody decided in time now needs a security lead",
    True,
    True,
    room="security",
    mandatory=True,
    audience=("security-leads",),
)
INCIDENT = Category(
    "incident",
    "Incident",
    "Several people reported the same problem, so an incident was opened",
    True,
    False,
    "ops",
    shareable=True,
)
ACCESS_UPDATE = Category(
    "access_update", "Your access", "Your access was granted, denied, escalated, expired or removed", True, False
)
ROLE_CHANGE = Category("role_change", "Role change", "A role change was asked for or decided", True, False)
PROBE = Category("test", "Connection test", "A test message sent from the Integrations page", True, True)
CATEGORIES = (APPROVAL_WAITING, SECURITY_ESCALATION, INCIDENT, ACCESS_UPDATE, ROLE_CHANGE)
BY_KEY = {category.key: category for category in CATEGORIES}
KIND_CATEGORIES = {"role": ROLE_CHANGE, "incident": INCIDENT, "access": ACCESS_UPDATE}


def classify(notice: Notice) -> Category | None:
    if notice.kind in BY_KEY:
        return BY_KEY[notice.kind]
    if notice.kind in KIND_CATEGORIES:
        return KIND_CATEGORIES[notice.kind]
    if notice.kind != APPROVAL_KIND:
        return None
    if notice.link != APPROVALS_LINK:
        return ACCESS_UPDATE
    return SECURITY_ESCALATION if notice.title.startswith(ESCALATED) else APPROVAL_WAITING


def default_for(category: Category, channel: str) -> bool:
    return category.chat if channel == CHAT else category.email


def relevant(category: Category, groups: Sequence[str]) -> bool:
    return not category.audience or any(group in category.audience for group in groups)


def locked(category: Category, channel: str) -> bool:
    return category.mandatory and default_for(category, channel)


def wants(category: Category, channel: str, preferences: Preferences) -> bool:
    if locked(category, channel):
        return True
    return preferences.get((category.key, channel), default_for(category, channel))


def personal_key(notice: Notice) -> str:
    return f"n:{notice.notification_id}"


def broadcast_key(notice: Notice) -> str:
    text = "\x1f".join((notice.kind, notice.title, notice.body, notice.link, notice.created_at.isoformat()))
    return "b:" + hashlib.sha256(text.encode()).hexdigest()[:32]


def room_routes(room: str, status: ChannelStatus, key: str) -> list[Route]:
    target = f"#{room}"
    reach = ((SLACK, status.slack_rooms), (TEAMS, status.teams_rooms))
    routes = [Route(channel, target, key, target, "room") for channel, rooms in reach if room in rooms]
    return routes or [Route(PREVIEW, target, key, target, "room")]


def personal_routes(
    category: Category, person: Person | None, preferences: Preferences, status: ChannelStatus, key: str
) -> list[Route]:
    if person is None or not person.active or not person.email:
        return []
    routes: list[Route] = []
    if wants(category, CHAT, preferences):
        reach = ((SLACK, status.slack_dm), (TEAMS, status.teams_dm))
        chats = [Route(channel, person.email, key, person.display_name, "dm") for channel, on in reach if on]
        routes += chats or [Route(PREVIEW, f"dm:{person.email}", key, person.display_name, "dm")]
    if wants(category, EMAIL, preferences):
        channel, target = (EMAIL, person.email) if status.email else (PREVIEW, f"email:{person.email}")
        routes.append(Route(channel, target, key, person.display_name, "email"))
    return routes


def route(
    notice: Notice, category: Category, person: Person | None, preferences: Preferences, status: ChannelStatus
) -> list[Route]:
    routes = personal_routes(category, person, preferences, status, personal_key(notice))
    shared = broadcast_key(notice)
    if category.room:
        routes += room_routes(category.room, status, shared)
    if status.webhook and category.shareable:
        routes.append(Route(WEBHOOK, WEBHOOK_TARGET, shared, "webhook", "event"))
    return routes


def _probe_room(rooms: frozenset[str]) -> str:
    return "ops" if "ops" in rooms else min(rooms)


def _chat_probe(channel: str, dm: bool, rooms: frozenset[str], email: str, audience: str, key: str) -> Route:
    if dm and email:
        return Route(channel, email, key, audience, "dm")
    if rooms:
        room = f"#{_probe_room(rooms)}"
        return Route(channel, room, key, room, "room")
    return Route(PREVIEW, f"dm:{email}", key, audience, "dm")


def probe_route(channel: str, status: ChannelStatus, email: str, audience: str, key: str, phone: str = "") -> Route:
    if channel == SLACK:
        return _chat_probe(SLACK, status.slack_dm, status.slack_rooms, email, audience, key)
    if channel == TEAMS:
        return _chat_probe(TEAMS, status.teams_dm, status.teams_rooms, email, audience, key)
    if channel == EMAIL:
        if status.email and email:
            return Route(EMAIL, email, key, audience, "email")
        return Route(PREVIEW, f"email:{email}", key, audience, "email")
    if channel == SMS:
        if status.sms and phone:
            return Route(SMS, phone, key, audience, "sms")
        return Route(PREVIEW, f"sms:{phone}", key, audience, "sms")
    if channel == WEBHOOK:
        if status.webhook:
            return Route(WEBHOOK, WEBHOOK_TARGET, key, "webhook", "event")
        return Route(PREVIEW, "webhook", key, "webhook", "event")
    return Route(PREVIEW, f"dm:{email}", key, audience, "dm")


def status_from(channels: Mapping[str, Any]) -> ChannelStatus:
    slack, teams, email, sms, webhook = (channels.get(name) or {} for name in (SLACK, TEAMS, EMAIL, SMS, WEBHOOK))
    return ChannelStatus(
        slack_dm=bool(slack.get("dm")),
        teams_dm=bool(teams.get("dm")),
        email=bool(email.get("configured")),
        webhook=bool(webhook.get("configured")),
        sms=bool(sms.get("configured")),
        slack_rooms=frozenset(slack.get("rooms") or ()),
        teams_rooms=frozenset(teams.get("rooms") or ()),
    )
