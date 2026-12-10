import math
import random
import uuid
from collections import Counter
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from textwrap import shorten
from typing import Any

from common.names import POLICY_APPROVER, Synthetic

Row = dict[str, Any]

SEED = 273
DAYS = 91
MIN_DAYS = 28
NAMESPACE = uuid.UUID("5eed5eed-0273-0000-8000-000000000273")
OFFSET = timedelta(hours=-8)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
SAFETY = timedelta(minutes=5)
CUTOFF = timedelta(minutes=30)
SLA = timedelta(hours=4)
EXPIRE_AFTER = timedelta(hours=24)
GROUPS_KEY = f"{Synthetic.KEY_PREFIX}history"
LEASES_FROM = 0.16
EXPIRY_FROM = 0.33
POLICY_FROM = 0.2
REVIEW = (0.4, 0.67)
WORK = (8, 19)
HOURS = tuple(range(7, 23))
HOUR_WEIGHTS = (1, 4, 8, 10, 9, 5, 7, 9, 8, 6, 3, 1.5, 1, 0.5, 0.4, 0.2)
WEEKDAY = (1.0, 1.0, 1.0, 1.0, 0.92, 0.1, 0.06)
ANSWERED, REFUSED, BLOCKED = "answered-from-sources", "refused-ungrounded", "unsafe-answer-blocked"
HANDOFF = {ANSWERED: 1.0, REFUSED: 0.72, BLOCKED: 0.5}
SOLVED = (0.36, 0.71)
REPLIES = {
    ANSWERED: "It pointed me to the right guide, but I still need a hand.",
    REFUSED: "I couldn't find this in the documents you're allowed to read.",
    BLOCKED: "I can't help with that safely. Please contact the IT helpdesk directly.",
}
GUARDRAILS = (
    ("secrets-redacted", 0.015),
    ("injection-stripped", 0.006),
    ("unsupported-number-retried", 0.025),
    ("copied-passage-retried", 0.015),
    ("declined-by-model", 0.01),
)
CACHE_ANSWER = "Synthetic demo answer. It is never served: no real user has this groups key."
INFRA = frozenset({"VPN", "Wi-Fi"})


@dataclass(frozen=True)
class Person:
    user_id: str
    department: str
    manager: str | None
    approves: bool
    adopts: float
    asks: float
    requests: float
    joins: float = 0.0


PEOPLE = (
    Person("erin", "Engineering", "carol", False, 0.0, 1.3, 0.35),
    Person("sam", "IT", "tom", False, 0.0, 0.8, 0.0),
    Person("alice", "Engineering", "carol", False, 0.0, 1.2, 0.35),
    Person("omar", "Engineering", "carol", False, 0.0, 1.0, 0.3),
    Person("carol", "Engineering", "ravi", True, 0.0, 0.8, 0.15),
    Person("kim", "IT", "tom", False, 0.0, 0.7, 0.05),
    Person("priya", "Security", "dave", False, 0.0, 0.8, 0.15),
    Person("zoe", "Engineering", "jun", False, 0.0, 1.1, 0.3),
    Person("tom", "IT", "dave", True, 0.0, 0.6, 0.1),
    Person("li", "Engineering", "jun", False, 0.0, 1.0, 0.25),
    Person("dave", "Security", "maya", True, 0.0, 0.7, 0.12),
    Person("leo", "Engineering", "carol", False, 0.12, 1.1, 0.3),
    Person("jun", "Engineering", "ravi", True, 0.15, 0.7, 0.12),
    Person("ravi", "Engineering", "maya", True, 0.2, 0.6, 0.1),
    Person("bob", "Engineering", "jun", False, 0.25, 1.0, 0.0),
    Person("noah", "Engineering", "jun", False, 0.28, 1.0, 0.25),
    Person("frank", "Finance", "grace", False, 0.32, 0.9, 0.25),
    Person("grace", "Finance", "fiona", True, 0.36, 0.6, 0.1),
    Person("mike", "Sales", "sofia", False, 0.4, 0.8, 0.12),
    Person("fiona", "Finance", "maya", True, 0.44, 0.6, 0.1),
    Person("helen", "People", "maya", True, 0.48, 0.6, 0.08),
    Person("rita", "Sales", "sofia", False, 0.5, 0.8, 0.12),
    Person("paul", "Sales", "sofia", False, 0.55, 0.7, 0.1),
    Person("ivan", "People", "helen", False, 0.58, 0.7, 0.08),
    Person("maya", "Executive", None, True, 0.62, 0.5, 0.15),
    Person("sofia", "Sales", "maya", True, 0.66, 0.6, 0.08),
    Person("uma", "Executive", "maya", False, 0.7, 0.5, 0.05),
    Person("quinn", "Sales", "sofia", False, 0.74, 0.8, 0.0),
    Person("owen", "Finance", "grace", False, 0.79, 1.0, 0.25, joins=0.77),
)
APPROVERS = frozenset(person.user_id for person in PEOPLE if person.approves)
RESOURCES = {
    "prod-db": ("Production database", "medium"),
    "payroll-db": ("Payroll database", "high"),
    "gcp-antara-prod": ("GCP project antara-prod", "high"),
    "aws-sandbox": ("AWS sandbox account", "medium"),
    "analytics-sandbox": ("Analytics sandbox", "low"),
    "gke-antara": ("Kubernetes namespace antara", "medium"),
    "vm-build-runner": ("VM build-runner-01", "medium"),
    "vm-bastion": ("VM bastion-01", "high"),
    "vpn": ("Corporate VPN", "medium"),
    "finance-reports": ("Finance reports share", "medium"),
    "crm": ("CRM", "medium"),
    "jira": ("Jira", "low"),
    "confluence": ("Confluence", "low"),
    "github": ("GitHub organization", "medium"),
    "jenkins": ("Jenkins", "low"),
}
AUTO_APPROVED = frozenset({"confluence", "jira", "analytics-sandbox"})
WANTS = {
    "Engineering": {
        "github": 12,
        "jira": 14,
        "confluence": 10,
        "prod-db": 9,
        "gke-antara": 8,
        "aws-sandbox": 7,
        "analytics-sandbox": 10,
        "vm-build-runner": 5,
        "jenkins": 5,
        "gcp-antara-prod": 4,
        "vm-bastion": 2,
        "vpn": 3,
    },
    "Finance": {
        "finance-reports": 12,
        "analytics-sandbox": 20,
        "crm": 7,
        "confluence": 7,
        "jira": 4,
        "payroll-db": 3,
    },
    "Executive": {"crm": 6, "finance-reports": 6, "analytics-sandbox": 7, "confluence": 4},
    "Security": {"prod-db": 4, "confluence": 5, "jira": 6, "github": 3, "gke-antara": 3, "analytics-sandbox": 4},
    "IT": {"vpn": 6, "jira": 8, "confluence": 6, "gke-antara": 3, "vm-build-runner": 3, "vm-bastion": 2},
    "People": {"confluence": 8, "finance-reports": 4, "payroll-db": 3, "jira": 3, "analytics-sandbox": 4},
    "Sales": {"crm": 14, "confluence": 6, "analytics-sandbox": 6, "jira": 3, "finance-reports": 2},
}
WRITES = {
    "Engineering": 0.28,
    "Finance": 0.12,
    "Executive": 0.05,
    "Security": 0.15,
    "IT": 0.2,
    "People": 0.08,
    "Sales": 0.1,
}
LEASES = {
    "read": (8 * HOUR, DAY, 3 * DAY, 7 * DAY, 14 * DAY),
    "write": (2 * HOUR, 8 * HOUR, DAY, 3 * DAY),
}
LEGACY = (
    ("erin", "gcp-antara-prod", "admin"),
    ("erin", "vm-bastion", "admin"),
    ("alice", "prod-db", "write"),
    ("leo", "github", "admin"),
    ("bob", "github", "write"),
    ("carol", "aws-sandbox", "write"),
    ("ravi", "github", "admin"),
    ("frank", "finance-reports", "write"),
    ("sam", "vm-bastion", "write"),
    ("leo", "prod-db", "read"),
    ("frank", "crm", "read"),
    ("alice", "jira", "read"),
    ("bob", "confluence", "read"),
)
QUESTIONS = {
    "VPN": (
        "How do I set up the VPN on my Mac?",
        "VPN keeps disconnecting every few minutes",
        "Do I need the VPN to reach Jira from home?",
        "The VPN says my certificate expired",
        "Which VPN gateway should I use when travelling?",
    ),
    "MFA": (
        "How do I reset my MFA?",
        "I got a new phone, how do I move my authenticator?",
        "MFA push notifications are not arriving",
        "Can I use a hardware security key for MFA?",
    ),
    "Password": (
        "How do I reset my password?",
        "I'm locked out after too many attempts",
        "What are the password rules?",
        "How often do I have to change my password?",
    ),
    "Access": (
        "How do I get read access to the production database?",
        "Who approves access to the finance reports?",
        "How long does access to the AWS sandbox last?",
        "How do I request access to the GitHub organization?",
    ),
    "Software": (
        "How do I install Docker Desktop?",
        "Can I install Homebrew on my work laptop?",
        "How do I get a Figma license?",
        "Which software is approved for screen recording?",
    ),
    "Laptop": (
        "My laptop battery drains really fast",
        "How do I request a new laptop?",
        "External monitor not detected on my MacBook",
        "My laptop fan is very loud during calls",
    ),
    "Wi-Fi": ("How do guests get on the office Wi-Fi?", "Office Wi-Fi keeps dropping in the meeting rooms"),
    "Email": (
        "How do I set up my email signature?",
        "Outlook calendar is not syncing on my phone",
        "How do I share my calendar with my team?",
    ),
    "Security": (
        "I think I got a phishing message, what do I do?",
        "My work phone was stolen",
        "How do I report a suspicious login?",
    ),
    "Policy": (
        "What is the travel expense policy?",
        "What is the remote work policy for working abroad?",
        "What is the policy on personal devices?",
    ),
}
TOPIC_WEIGHTS = {
    "Engineering": {
        "VPN": 14,
        "Access": 16,
        "Software": 14,
        "Laptop": 8,
        "MFA": 9,
        "Password": 7,
        "Wi-Fi": 4,
        "Email": 4,
        "Security": 5,
        "Policy": 5,
    },
    "Finance": {
        "Email": 10,
        "Access": 10,
        "Password": 10,
        "MFA": 9,
        "VPN": 8,
        "Policy": 12,
        "Laptop": 6,
        "Software": 5,
        "Security": 5,
        "Wi-Fi": 4,
    },
    "Executive": {
        "Policy": 12,
        "Email": 10,
        "MFA": 8,
        "Security": 8,
        "Laptop": 6,
        "VPN": 6,
        "Access": 5,
        "Password": 5,
        "Software": 4,
        "Wi-Fi": 3,
    },
    "Security": {
        "Security": 15,
        "Access": 10,
        "MFA": 10,
        "VPN": 6,
        "Policy": 8,
        "Password": 6,
        "Software": 5,
        "Email": 4,
        "Laptop": 4,
        "Wi-Fi": 2,
    },
    "IT": {
        "VPN": 12,
        "Access": 12,
        "MFA": 10,
        "Software": 10,
        "Wi-Fi": 6,
        "Laptop": 6,
        "Password": 6,
        "Security": 6,
        "Email": 4,
        "Policy": 4,
    },
    "People": {
        "Policy": 16,
        "Email": 10,
        "Password": 9,
        "MFA": 8,
        "Laptop": 7,
        "Access": 6,
        "Software": 5,
        "VPN": 5,
        "Security": 4,
        "Wi-Fi": 3,
    },
    "Sales": {
        "Email": 14,
        "VPN": 10,
        "MFA": 10,
        "Password": 10,
        "Laptop": 8,
        "Policy": 8,
        "Access": 7,
        "Software": 5,
        "Wi-Fi": 5,
        "Security": 4,
    },
}
PROBLEMS = {
    "Laptop": (
        "Laptop battery drains in under two hours",
        "External monitor not detected on the dock",
        "Laptop keyboard keys sticking",
        "Need a replacement charger",
        "Laptop overheats during video calls",
    ),
    "Software": (
        "Install Docker Desktop",
        "Need a Tableau licence",
        "Upgrade to the latest Xcode",
        "Install the Postgres client tools",
        "Figma licence for the new project",
    ),
    "VPN": ("VPN client crashes on startup", "VPN connects but no internal sites load"),
    "MFA": ("Lost my phone with the authenticator app", "MFA prompt loops on login"),
    "Password": ("Locked out after password change", "Password reset email never arrives"),
    "Wi-Fi": ("Office Wi-Fi drops in meeting room 3", "Wi-Fi certificate prompt on every connect"),
    "Access": (
        "Need access to the finance reports share",
        "Please grant me access to the GitHub organization",
        "Need read access to the production database",
        "Access to the AWS sandbox for a spike",
    ),
}
PROBLEM_TOPICS = {"Laptop": 34, "Software": 26, "VPN": 12, "MFA": 10, "Password": 10, "Wi-Fi": 8}
BEFORE_ANTARA = {"Laptop": 20, "Software": 18, "VPN": 12, "MFA": 10, "Password": 14, "Access": 26}
PRIORITIES = {"high": 15, "medium": 60, "low": 25}
PICKUPS = ("Picked this up, looking now.", "On it. I'll update you here.", "Thanks for the details, taking a look.")
FOLLOW_UPS = ("Any update on this?", "Adding a screenshot of the error.", "It happened again this morning.")
FIXES = {
    "VPN": "Reissued your VPN profile. Reconnect and it should hold.",
    "MFA": "Reset your MFA enrolment. Set it up again at your next sign-in.",
    "Password": "Unlocked the account and sent a reset link.",
    "Laptop": "Replaced the part. The laptop is ready at the desk.",
    "Software": "Installed and licensed. Restart once to finish.",
    "Access": "Access added. It can take a few minutes to show up.",
    "Wi-Fi": "Moved you to the corporate network. The signal is fine now.",
    "Email": "Fixed the mailbox rule. Mail is flowing again.",
    "Security": "Checked the account: no compromise found, password rotated.",
    "Policy": "Shared the policy page and confirmed the details with HR.",
}
DENIALS = (
    "Read access covers this; ask again if read is not enough.",
    "Not needed for your current project.",
    "Please go through the data owner first.",
)


@dataclass(frozen=True)
class Spike:
    share: float
    hour: float
    title: str
    system: str
    topic: str
    reporters: int
    lasts: timedelta
    lines: tuple[str, ...]


SPIKES = (
    Spike(
        0.42,
        10.2,
        "VPN gateway is down for everyone",
        "vpn",
        "VPN",
        9,
        timedelta(hours=2, minutes=36),
        ("VPN is down, I can't connect", "VPN times out at sign-in", "Is the VPN down? Nothing internal loads"),
    ),
    Spike(
        0.78,
        14.4,
        "MFA push notifications are not arriving",
        "sso",
        "MFA",
        7,
        timedelta(hours=1, minutes=24),
        ("No MFA push on my phone", "Sign-in is stuck waiting for MFA", "MFA prompt never shows up"),
    ),
)
BACKGROUND = (
    ("Printer on floor 2 is offline", "printer", ("The floor 2 printer is offline", "Can't print on floor 2")),
    ("Jira is very slow this morning", "jira", ("Jira pages take a minute to load", "Jira is crawling")),
    ("Slack messages are delayed", "slack", ("Slack messages arrive minutes late",)),
    ("Outlook cannot reach the mail server", "email", ("Outlook says it is disconnected",)),
    ("Guest Wi-Fi is not handing out addresses", "wifi", ("Guests can't join the Wi-Fi",)),
    ("Internet is slow in the office", "internet", ("The internet is really slow today",)),
)


@dataclass
class History:
    audit: list[Row] = field(default_factory=list)
    tickets: list[Row] = field(default_factory=list)
    comments: list[Row] = field(default_factory=list)
    approvals: list[Row] = field(default_factory=list)
    grants: list[Row] = field(default_factory=list)
    tool_actions: list[Row] = field(default_factory=list)
    incidents: list[Row] = field(default_factory=list)
    reports: list[Row] = field(default_factory=list)
    updates: list[Row] = field(default_factory=list)
    cache: list[Row] = field(default_factory=list)


@dataclass(frozen=True)
class Route:
    approver_id: str | None
    group: str
    decider: str
    auto: bool
    note: str


def counts(history: History) -> dict[str, int]:
    return {item.name: len(getattr(history, item.name)) for item in fields(history)}


def seed_uuid(key: str) -> str:
    digest = uuid.uuid5(NAMESPACE, key).hex
    return f"{Synthetic.UUID_PREFIX}-{digest[8:12]}-0{digest[13:16]}-{digest[16:20]}-{digest[20:]}"


def smooth(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)


def blend(start: float, finish: float, share: float) -> float:
    return start + (finish - start) * share


def decay(start: float, finish: float, share: float) -> float:
    return start * (finish / start) ** share


def poisson(rng: random.Random, rate: float) -> int:
    limit, count, product = math.exp(-rate), 0, rng.random()
    while product > limit:
        count += 1
        product *= rng.random()
    return count


def pick(rng: random.Random, weights: dict[str, float]) -> str:
    return rng.choices(list(weights), list(weights.values()))[0]


def display(user_id: str) -> str:
    return user_id.capitalize()


class Builder:
    def __init__(self, end: datetime, days: int, seed: int) -> None:
        local = end + OFFSET
        self.end = end
        self.days = days
        self.rng = random.Random(seed)
        self.start = datetime(local.year, local.month, local.day, tzinfo=UTC) - OFFSET - DAY * (days - 1)
        self.history = History()
        self.serial = 0
        self.carry = 0.0
        self.cached: Counter[str] = Counter()
        self.first_asked: dict[str, datetime] = {}
        self.permanent: list[Row] = []
        self.spikes = {self.weekday_from(round(spike.share * days)): spike for spike in SPIKES}

    def build(self) -> History:
        self.legacy()
        for day in range(self.days):
            for person in PEOPLE:
                self.person_day(person, day)
            self.incidents_on(day)
        self.review()
        self.answer_cache()
        return self.history

    def key(self, kind: str) -> str:
        self.serial += 1
        return f"{Synthetic.KEY_PREFIX}{kind}-{self.serial:05d}"

    def audit(self, actor: str, action: str, at: datetime, **detail: Any) -> None:
        self.history.audit.append(
            {"actor_id": actor, "action": action, "detail": {**detail, Synthetic.FLAG: True}, "created_at": at}
        )

    def day_start(self, day: int) -> datetime:
        return self.start + DAY * day

    def weekday(self, day: int) -> int:
        return (self.day_start(day) + OFFSET).weekday()

    def weekday_from(self, day: int) -> int:
        while self.weekday(day) >= 5:
            day += 1
        return day

    def share(self, moment: datetime) -> float:
        return min(1.0, max(0.0, (moment - self.start) / (self.end - self.start)))

    def at_work(self, day: int) -> datetime:
        hour = self.rng.choices(HOURS, HOUR_WEIGHTS)[0]
        return self.day_start(day) + HOUR * hour + SECOND * self.rng.randrange(3600)

    def working(self, moment: datetime) -> datetime:
        local = moment + OFFSET
        if local.weekday() < 5 and WORK[0] <= local.hour < WORK[1]:
            return moment
        morning = datetime(local.year, local.month, local.day, tzinfo=UTC) + DAY * (local.hour >= WORK[1])
        while morning.weekday() >= 5:
            morning += DAY
        return morning - OFFSET + HOUR * WORK[0] + MINUTE * self.rng.randrange(120)

    def legacy(self) -> None:
        for user_id, resource_id, role in LEGACY:
            row = {
                "grant_id": seed_uuid(self.key("grant")),
                "run_id": self.key("legacy"),
                "requester_id": user_id,
                "system": RESOURCES[resource_id][0],
                "role": role,
                "granted_at": self.working(self.start - DAY * self.rng.uniform(90, 400)),
                "expires_at": None,
                "revoked_at": None,
            }
            self.history.grants.append(row)
            self.permanent.append(row)

    def person_day(self, person: Person, day: int) -> None:
        share = day / self.days
        if share < person.joins:
            return
        pace = WEEKDAY[self.weekday(day)]
        if share < person.adopts:
            for _ in range(poisson(self.rng, 0.08 * pace)):
                self.problem(person, day, BEFORE_ANTARA, by_tool=False)
            return
        engaged = pace * min(1.0, 0.45 + 0.06 * (day - person.adopts * self.days))
        for _ in range(poisson(self.rng, person.asks * engaged)):
            self.question(person, self.at_work(day))
        for _ in range(poisson(self.rng, person.requests * engaged)):
            self.access_request(person, self.at_work(day))
        for _ in range(poisson(self.rng, 0.045 * pace)):
            self.problem(person, day, PROBLEM_TOPICS, by_tool=True)

    def question(self, person: Person, at: datetime, topic: str | None = None) -> None:
        topic = topic or pick(self.rng, TOPIC_WEIGHTS[person.department])
        text = self.rng.choice(QUESTIONS[topic])
        run_id = self.key("run")
        progress = smooth(self.share(at))
        self.carry += blend(*SOLVED, progress)
        roll = self.rng.random()
        if self.carry >= 1:
            self.carry -= 1
            outcome, handed = ANSWERED, False
        else:
            outcome = BLOCKED if roll < 0.04 else ANSWERED if roll < 0.2 else REFUSED
            handed = self.rng.random() < HANDOFF[outcome]
        cached = not handed and outcome == ANSWERED and self.rng.random() < blend(0.04, 0.3, progress)
        done = at + SECOND * (self.rng.uniform(0.3, 1.2) if cached else self.rng.uniform(2.5, 14))
        if done >= self.end - CUTOFF:
            return
        if cached:
            self.cached[text] += 1
            self.first_asked.setdefault(text, at)
        else:
            self.audit(person.user_id, "agent.retrieve", at, query=text, chunk_ids=[], run_id=run_id)
        self.audit("agent", f"harness.{outcome}", done, run_id=run_id)
        for event, chance in GUARDRAILS:
            if outcome == ANSWERED and self.rng.random() < chance:
                self.audit("agent", f"harness.{event}", done, run_id=run_id)
        if handed:
            title = f"Help with: {shorten(text, 80, placeholder='…')}"
            description = f"{person.user_id} asked: {text}\n\nThe assistant answered: {REPLIES[outcome]}"
            self.ticket(person, done + MINUTE * self.rng.uniform(0.5, 8), title, description, "medium", topic, run_id)

    def problem(self, person: Person, day: int, topics: dict[str, float], by_tool: bool) -> None:
        topic = pick(self.rng, topics)
        title = self.rng.choice(PROBLEMS[topic])
        priority = pick(self.rng, PRIORITIES)
        created = self.at_work(day)
        description = f"{title}. Reported by {display(person.user_id)}."
        self.ticket(person, created, title, description, priority, topic, None, by_tool)

    def ticket(
        self,
        person: Person,
        created: datetime,
        title: str,
        description: str,
        priority: str,
        topic: str,
        run_id: str | None,
        by_tool: bool = False,
    ) -> None:
        progress = smooth(self.share(created))
        assignee = "erin" if topic in INFRA else "sam"
        first = self.working(created + MINUTE * self.rng.lognormvariate(math.log(blend(95, 18, progress)), 0.7))
        fixed = self.working(created + HOUR * self.rng.lognormvariate(math.log(decay(20, 4.5, progress)), 0.85))
        resolved = max(fixed, first + MINUTE * self.rng.uniform(5, 40))
        reply = first + MINUTE * self.rng.uniform(5, 90) if self.rng.random() < 0.3 else None
        if resolved >= self.end - SAFETY:
            return
        ticket_id = seed_uuid(self.key("ticket"))
        self.history.tickets.append(
            {
                "ticket_id": ticket_id,
                "title": title,
                "description": description,
                "priority": priority,
                "status": "RESOLVED",
                "requester_id": person.user_id,
                "assignee_id": assignee,
                "handoff_run_id": run_id,
                "created_at": created,
                "updated_at": resolved,
            }
        )
        notes = [(assignee, self.rng.choice(PICKUPS), first)]
        if reply is not None and reply < resolved:
            notes.append((person.user_id, self.rng.choice(FOLLOW_UPS), reply))
        notes.append((assignee, FIXES[topic], resolved))
        self.history.comments += [
            {"ticket_id": ticket_id, "author_id": author, "text": text, "created_at": at} for author, text, at in notes
        ]
        if by_tool:
            output = {"ticket_id": ticket_id, "status": "OPEN"}
            arguments = {"title": title, "description": description, "priority": priority}
            self.tool(person, "create_ticket", arguments, output, created)

    def tool(self, person: Person, name: str, arguments: Row, output: Row, at: datetime) -> None:
        key = self.key("tool")
        self.history.tool_actions.append(
            {
                "idempotency_key": key,
                "tool": name,
                "arguments": arguments,
                "user_id": person.user_id,
                "status": "COMPLETED",
                "result": output,
                "created_at": at - SECOND,
                "completed_at": at,
            }
        )
        self.audit(person.user_id, f"tool.{name}", at, idempotency_key=key, output=output)

    def route(self, person: Person, resource_id: str, role: str, share: float) -> Route:
        name, risk = RESOURCES[resource_id]
        if share >= POLICY_FROM and risk == "low" and role == "read" and resource_id in AUTO_APPROVED:
            note = f"Read access to {name} is pre-approved by policy for low-risk systems."
            return Route(None, POLICY_APPROVER, POLICY_APPROVER, True, note)
        if risk == "high":
            return Route(
                None, "security-leads", "dave", False, f"{name} is high risk, so a security lead must approve."
            )
        if person.manager in APPROVERS:
            note = f"Routed to {display(person.manager)}, {display(person.user_id)}'s manager."
            return Route(person.manager, "managers", person.manager, False, note)
        note = f"{display(person.user_id)} has no manager who can approve, so a security lead decides."
        return Route(None, "security-leads", "dave", False, note)

    def access_request(self, person: Person, at: datetime) -> None:
        resource_id = pick(self.rng, WANTS[person.department])
        name, risk = RESOURCES[resource_id]
        writes = WRITES[person.department] * (0.3 if risk == "low" else 1)
        role = "write" if self.rng.random() < writes else "read"
        share = self.share(at)
        route = self.route(person, resource_id, role, share)
        if route.auto:
            decided, status = at + SECOND * self.rng.uniform(0.8, 3), "APPROVED"
        else:
            waited = SECOND * self.rng.lognormvariate(math.log(decay(30 * 3600, 9 * 60, smooth(share))), 1.0)
            decided = self.working(at + waited) if waited > 45 * MINUTE else at + waited
            approve = self.rng.random() < (0.78 if risk == "high" else 0.91)
            status = "APPROVED" if approve else "DENIED"
            if share >= EXPIRY_FROM and decided - at > EXPIRE_AFTER:
                decided, status = at + EXPIRE_AFTER, "EXPIRED"
        granted = decided + SECOND * self.rng.uniform(2, 15) if status == "APPROVED" else None
        if (granted or decided) >= self.end - CUTOFF:
            return
        run_id = self.key("run")
        approval_id = seed_uuid(self.key("approval"))
        escalated = not route.auto and decided - at > SLA
        reason = f"{display(person.user_id)} needs {role} access to {name} for current work."
        self.history.approvals.append(
            {
                "approval_id": approval_id,
                "approval_key": self.key("approval-key"),
                "run_id": run_id,
                "requester_id": person.user_id,
                "system": name,
                "role": role,
                "reason": reason,
                "status": "GRANTED" if granted else status,
                "decided_by": None if status == "EXPIRED" else route.decider,
                "decided_at": decided,
                "escalated": escalated,
                "decision_note": route.note if route.auto else self.rng.choice(DENIALS) if status == "DENIED" else None,
                "approver_id": route.approver_id,
                "approver_group": route.group,
                "risk": risk,
                "resource_id": resource_id,
                "target": name,
                "route_note": route.note,
                "auto_approve": route.auto,
                "created_at": at,
            }
        )
        approver = route.approver_id or route.group
        self.audit(
            person.user_id,
            "approval.opened",
            at,
            approval_id=approval_id,
            run_id=run_id,
            tool="request_access",
            approver=approver,
            risk=risk,
            resource_id=resource_id,
        )
        if escalated:
            self.audit("system", "approval.escalated", at + SLA, approval_id=approval_id)
        if route.auto:
            self.audit(POLICY_APPROVER, "approval.auto-approved", decided, approval_id=approval_id)
        if status == "EXPIRED":
            self.audit("system", "approval.expired", decided, approval_id=approval_id)
        if granted:
            self.grant(person, resource_id, role, run_id, granted, reason)

    def grant(self, person: Person, resource_id: str, role: str, run_id: str, granted: datetime, reason: str) -> None:
        name = RESOURCES[resource_id][0]
        permanent = self.share(granted) < LEASES_FROM and self.rng.random() < 0.85
        lease = None if permanent else self.rng.choice(LEASES[role])
        released = self.rng.random() < 0.12
        portion = self.rng.uniform(0.15, 0.7)
        lag = SECOND * self.rng.uniform(4, 50)
        squeeze = self.rng.uniform(0.4, 0.9)
        grant_id = seed_uuid(self.key("grant"))
        expires = revoked = actor = why = None
        if lease is not None:
            expires = granted + lease
            revoked, actor, why = (
                (granted + lease * portion, person.user_id, "released")
                if released
                else (expires + lag, "system", "lease-ended")
            )
            if revoked >= self.end - SAFETY:
                expires = granted + (self.end - SAFETY - MINUTE - granted) * squeeze
                revoked, actor, why = expires + lag * 0.5, "system", "lease-ended"
        row = {
            "grant_id": grant_id,
            "run_id": run_id,
            "requester_id": person.user_id,
            "system": name,
            "role": role,
            "granted_at": granted,
            "expires_at": expires,
            "revoked_at": revoked,
        }
        self.history.grants.append(row)
        if permanent:
            self.permanent.append(row)
        lasts = None if expires is None else int((expires - granted).total_seconds())
        output = {"grant_id": grant_id, "system": name, "role": role, "status": "GRANTED", "lease_seconds": lasts}
        self.tool(person, "request_access", {"system": name, "role": role, "reason": reason}, output, granted)
        if resource_id == "gke-antara":
            binding = f"antara-{grant_id[-8:]}"
            self.audit(
                "system",
                "access.provisioned",
                granted + SECOND,
                grant_id=grant_id,
                connector="kubernetes",
                binding=binding,
            )
        if revoked is not None:
            self.audit(actor, "access.revoked", revoked, grant_id=grant_id, reason=why)

    def incidents_on(self, day: int) -> None:
        spike = self.spikes.get(day)
        if spike is not None:
            opened = self.day_start(day) + HOUR * spike.hour
            self.incident(spike.title, spike.system, spike.lines, opened, spike.reporters, spike.lasts, spike.topic)
        if self.weekday(day) < 5 and self.rng.random() < 0.09:
            title, system, lines = self.rng.choice(BACKGROUND)
            reporters = self.rng.randint(1, 3)
            self.incident(title, system, lines, self.at_work(day), reporters, HOUR * self.rng.uniform(0.5, 5), None)

    def incident(
        self,
        title: str,
        system: str,
        lines: tuple[str, ...],
        opened: datetime,
        reporters: int,
        lasts: timedelta,
        topic: str | None,
    ) -> None:
        resolved = opened + lasts
        present = [person for person in PEOPLE if self.share(opened) >= person.joins]
        people = self.rng.sample(present, reporters)
        spread = 45 if topic else 20
        times = [opened, *sorted(opened + MINUTE * self.rng.uniform(1, spread) for _ in people[1:])]
        if resolved >= self.end - SAFETY:
            return
        incident_id = seed_uuid(self.key("incident"))
        for index, (person, at) in enumerate(zip(people, times, strict=True)):
            report_id = self.key("report")
            text = self.rng.choice(lines)
            self.history.reports.append(
                {
                    "report_id": report_id,
                    "incident_id": incident_id,
                    "reporter_id": person.user_id,
                    "text": text,
                    "created_at": at,
                }
            )
            action = "incident.opened" if index == 0 else "incident.linked"
            self.audit(person.user_id, action, at, incident_id=incident_id, report_id=report_id)
        self.history.incidents.append(
            {
                "incident_id": incident_id,
                "title": title,
                "system": system,
                "status": "RESOLVED",
                "reporter_count": reporters,
                "created_at": opened,
                "updated_at": resolved,
            }
        )
        checked = opened + MINUTE * self.rng.uniform(6, 15)
        self.history.updates += [
            {
                "incident_id": incident_id,
                "author_id": "erin",
                "kind": "update",
                "text": f"Investigating: {title}.",
                "created_at": checked,
            },
            {
                "incident_id": incident_id,
                "author_id": "erin",
                "kind": "resolved",
                "text": "Fixed and monitoring.",
                "created_at": resolved,
            },
        ]
        if topic is not None:
            using = [person for person in present if self.share(opened) >= person.adopts]
            for person in self.rng.sample(using, min(6, len(using))):
                self.question(person, opened + MINUTE * self.rng.uniform(1, 50), topic)

    def review(self) -> None:
        low, high = (round(share * self.days) for share in REVIEW)
        for row in self.permanent:
            revoked = self.working(self.at_work(self.rng.randrange(low, high)))
            row["revoked_at"] = max(revoked, row["granted_at"] + HOUR)
            self.audit("dave", "access.revoked", row["revoked_at"], grant_id=row["grant_id"], reason="access-review")

    def answer_cache(self) -> None:
        self.history.cache = [
            {
                "cache_id": seed_uuid(f"cache:{text}"),
                "question": text,
                "groups_key": GROUPS_KEY,
                "answer": CACHE_ANSWER,
                "hits": hits,
                "created_at": self.first_asked[text],
            }
            for text, hits in self.cached.most_common(30)
        ]


def generate(end: datetime, days: int = DAYS, seed: int = SEED) -> History:
    if days < MIN_DAYS:
        raise ValueError(f"Generate at least {MIN_DAYS} days so the first and last two weeks do not overlap")
    return Builder(end, days, seed).build()
