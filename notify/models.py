from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

SLACK = "slack"
TEAMS = "teams"
EMAIL = "email"
WEBHOOK = "webhook"
SMS = "sms"
PREVIEW = "preview"
TRANSPORTS = (SLACK, TEAMS, EMAIL, SMS, WEBHOOK, PREVIEW)

CHAT = "chat"
PERSONAL_CHANNELS = (CHAT, EMAIL)

ROOMS = ("security", "ops")
APPROVER_ROOMS = frozenset({"security"})

PENDING = "PENDING"
SENT = "SENT"
FAILED = "FAILED"
SKIPPED = "SKIPPED"
RETRIED = "RETRIED"
STATUSES = (PENDING, SENT, FAILED, SKIPPED)

Preferences = dict[tuple[str, str], bool]


@dataclass(frozen=True)
class Notice:
    notification_id: int
    user_id: str
    kind: str
    title: str
    body: str
    link: str
    created_at: datetime


@dataclass(frozen=True)
class Person:
    user_id: str
    display_name: str
    email: str = ""
    active: bool = True


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    description: str
    chat: bool
    email: bool
    room: str | None = None
    mandatory: bool = False
    shareable: bool = False
    audience: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChannelStatus:
    slack_dm: bool = False
    teams_dm: bool = False
    email: bool = False
    webhook: bool = False
    sms: bool = False
    slack_rooms: frozenset[str] = frozenset()
    teams_rooms: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Route:
    channel: str
    target: str
    dedupe_key: str
    audience: str
    intent: str


@dataclass(frozen=True)
class Message:
    category: str
    label: str
    title: str
    body: str
    url: str
    audience: str
    tone: str
    facts: tuple[tuple[str, str], ...] = ()
    event_id: str = ""
    created_at: str = ""


@dataclass(frozen=True)
class Delivery:
    channel: str
    target: str
    dedupe_key: str
    category: str
    title: str
    payload: dict[str, Any]
    notification_id: int | None = None


@dataclass(frozen=True)
class Outgoing:
    delivery_id: int
    channel: str
    target: str
    attempts: int
    payload: dict[str, Any]


@dataclass(frozen=True)
class ChannelReceipt:
    detail: dict[str, Any] = field(default_factory=dict)


class ChannelError(Exception):
    def __init__(
        self, message: str, retryable: bool = True, retry_after: float | None = None, unreachable: bool = False
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.unreachable = unreachable
