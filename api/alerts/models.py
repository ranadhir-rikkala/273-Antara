from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

CRITICAL = "critical"
ERROR = "error"
WARNING = "warning"
INFO = "info"
SEVERITIES = (CRITICAL, ERROR, WARNING, INFO)
RANK = {CRITICAL: 4, ERROR: 3, WARNING: 2, INFO: 1}

FIRING = "firing"
RESOLVED = "resolved"
STATES = (FIRING, RESOLVED)

FIRED = "fired"
REFIRED = "refired"
REPEATED = "repeated"
CLEARED = "resolved"
LATE = "late"


@dataclass(frozen=True)
class Signal:
    fingerprint: str
    name: str
    status: str
    severity: str
    starts_at: datetime
    ends_at: datetime | None = None
    rule_id: str = ""
    summary: str = ""
    description: str = ""
    system: str = ""
    source_url: str = ""
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Alert:
    alert_id: int
    fingerprint: str
    name: str
    status: str
    severity: str
    starts_at: datetime
    fired_at: datetime
    last_seen_at: datetime
    ends_at: datetime | None = None
    rule_id: str = ""
    summary: str = ""
    description: str = ""
    system: str = ""
    source_url: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    fire_count: int = 1
    acked_by: str | None = None
    acked_at: datetime | None = None
    assignee: str | None = None
    silenced_until: datetime | None = None
    silenced_by: str | None = None
    incident_id: str | None = None


@dataclass(frozen=True)
class Contact:
    contact_id: int
    channel: str
    target: str
    label: str = ""
    min_severity: str = CRITICAL
    enabled: bool = True


@dataclass(frozen=True)
class Event:
    kind: str
    actor: str
    detail: str
    at: datetime


Row = dict[str, Any]
