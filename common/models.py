from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class VersionStatus(StrEnum):
    UPLOADED = "UPLOADED"
    PROCESSING = "PROCESSING"
    READY = "READY"
    FAILED = "FAILED"
    DELETING = "DELETING"
    DELETED = "DELETED"


class Intent(StrEnum):
    QUESTION = "question"
    ACTION = "action"
    INCIDENT = "incident"


class RunStatus(StrEnum):
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    ESCALATED = "ESCALATED"
    COMPLETED = "COMPLETED"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"


@dataclass
class ConversationTurn:
    question: str
    answer: str


@dataclass
class UserContext:
    user_id: str
    groups: list[str] = field(default_factory=list)


@dataclass
class DirectoryEntry:
    user_id: str
    display_name: str
    title: str = ""
    department: str = ""
    manager_id: str | None = None
    groups: list[str] = field(default_factory=list)
    source: str = "local"
    active: bool = True
    cloud_principal: str = ""


@dataclass
class RoleChange:
    change_id: str
    user_id: str
    add: list[str]
    remove: list[str]
    reason: str
    requested_by: str
    status: str
    decided_by: str | None = None
    created_at: str | None = None
    decided_at: str | None = None


@dataclass(frozen=True)
class Resource:
    resource_id: str
    name: str
    kind: str
    risk: str
    aliases: tuple[str, ...] = ()
    auto_approve_read: bool = False
    owner_group: str = "managers"
    connector: str = "simulated"
    description: str = ""
    locator: str = ""
    owner_id: str = ""
    read_audience: tuple[str, ...] = ("everyone",)
    write_audience: tuple[str, ...] = ("everyone",)


@dataclass(frozen=True)
class Provisioning:
    grant_id: str
    connector: str
    locator: str
    principal: str
    role: str


@dataclass(frozen=True)
class ApprovalRoute:
    approver_id: str | None
    approver_group: str
    risk: str
    resource_id: str | None
    target: str
    auto_approve: bool
    note: str


@dataclass(frozen=True)
class ApprovalSummary:
    approval_id: str
    requester_id: str
    target: str
    role: str
    note: str = ""


@dataclass(frozen=True)
class StepPlan:
    kind: str
    approver_id: str | None
    approver_group: str
    reason: str


@dataclass
class ApprovalStep:
    request_id: str
    position: int
    total: int
    kind: str
    approver_id: str | None
    approver_group: str
    reason: str
    status: str = "WAITING"
    escalation_level: int = 0
    escalated_to: str | None = None
    delegated_from: str | None = None
    decided_by: str | None = None


@dataclass(frozen=True)
class ApprovalChain:
    request_id: str
    request_kind: str
    requester_id: str
    subject_id: str
    summary: str


@dataclass
class StepRef:
    request_id: str
    position: int


@dataclass(frozen=True)
class PendingAccess:
    approval_id: str
    approver_id: str | None
    approver_group: str
    escalation_level: int = 0
    escalated_to: str | None = None


@dataclass
class StepTicket:
    position: int
    total: int
    wait_seconds: int


@dataclass(frozen=True)
class QueueStats:
    backlog: int
    pollers: int


@dataclass
class ChunkResult:
    document_id: str
    version_id: str
    chunk_id: str
    text: str
    page_number: int
    score: float


@dataclass
class IngestRequest:
    document_id: str
    version_id: str
    object_key: str
    content_type: str


@dataclass
class ExtractedDocument:
    document_id: str
    version_id: str
    text_key: str


@dataclass
class ChunkedDocument:
    version_id: str
    chunk_ids: list[str]


@dataclass
class EmbedBatch:
    version_id: str
    chunk_ids: list[str]


@dataclass
class MarkFailedRequest:
    version_id: str
    reason: str


@dataclass
class IngestResult:
    version_id: str
    chunk_count: int
    status: str
    offloaded_batches: int = 0


@dataclass
class RetrieveRequest:
    query: str
    user: UserContext
    top_k: int = 5


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    requires_approval: bool = False


@dataclass
class ClarifyOption:
    label: str
    value: str
    detail: str = ""
    tone: str = ""


@dataclass
class Clarification:
    tool: str
    field: str
    question: str
    arguments: dict[str, Any] = field(default_factory=dict)
    options: list[ClarifyOption] = field(default_factory=list)
    request: str = ""


@dataclass
class ModelTurn:
    answer: str | None = None
    tool_call: ToolCall | None = None
    needs_input: bool = False
    flags: list[str] = field(default_factory=list)
    clarify: Clarification | None = None


@dataclass
class GenerateRequest:
    question: str
    chunks: list[ChunkResult]
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    allow_tools: bool = True
    tool_names: list[str] | None = None
    history: list[ConversationTurn] = field(default_factory=list)
    user: UserContext | None = None


@dataclass
class ToolRequest:
    idempotency_key: str
    call: ToolCall
    user: UserContext
    run_id: str = ""


@dataclass
class AccessLease:
    grant_id: str
    seconds: int


@dataclass
class ToolResult:
    idempotency_key: str
    status: str
    output: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentRunRequest:
    question: str
    user: UserContext
    history: list[ConversationTurn] = field(default_factory=list)
    preset: ToolCall | None = None
    pending: Clarification | None = None


@dataclass
class ClarificationReply:
    pending: Clarification
    reply: str
    user: UserContext


@dataclass
class ApprovalDecision:
    approved: bool
    approver_id: str
    comment: str = ""
    lease_seconds: int | None = None


@dataclass
class IncidentReport:
    report_id: str
    reporter: UserContext
    text: str


@dataclass
class IncidentResult:
    incident_id: str
    title: str
    created: bool
    reporter_count: int
    system: str | None = None
    latest_update: str | None = None


@dataclass
class CacheLookupRequest:
    question: str
    user: UserContext


@dataclass
class CachedAnswer:
    answer: str
    citations: list[ChunkResult]


@dataclass
class CacheStoreRequest:
    question: str
    user: UserContext
    answer: str
    citations: list[ChunkResult]


@dataclass
class ApprovalOpenRequest:
    approval_key: str
    run_id: str
    user: UserContext
    call: ToolCall


@dataclass
class AgentRunState:
    status: str
    answer: str | None = None
    citations: list[ChunkResult] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    escalated: bool = False
    approval_id: str | None = None
    intent: str | None = None
    incident: IncidentResult | None = None
    cached: bool = False
    needs_input: bool = False
    flags: list[str] = field(default_factory=list)
    requester_id: str = ""
    clarify: Clarification | None = None


@dataclass
class ReconcileReport:
    redriven: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BirthrightPolicy:
    policy_id: str
    resource_id: str
    role: str
    department: str = ""
    group: str = ""
    description: str = ""


@dataclass
class DirectoryAccount:
    entry: DirectoryEntry
    user_name: str = ""
    external_id: str = ""
    email: str = ""
    given_name: str = ""
    family_name: str = ""
    created_at: str | None = None
    updated_at: str | None = None


@dataclass
class PlannedGrant:
    resource_id: str
    name: str
    role: str
    why: str
    risk: str = ""
    live: bool = False
    policy_id: str = ""

    @property
    def label(self) -> str:
        return f"{self.role} on {self.name}"


@dataclass
class PlannedRevoke:
    grant_id: str
    system: str
    role: str
    why: str
    live: bool = False

    @property
    def label(self) -> str:
        return f"{self.role} on {self.system}"


@dataclass
class LifecyclePlan:
    kind: str
    user_id: str
    display_name: str
    grants: list[PlannedGrant] = field(default_factory=list)
    revokes: list[PlannedRevoke] = field(default_factory=list)
    keeps: list[PlannedRevoke] = field(default_factory=list)
    runs: list[AgentRunRequest] = field(default_factory=list)
    cancels: int = 0
    reroutes: int = 0
    owed: int = 0
    owned: list[str] = field(default_factory=list)
    reports: list[str] = field(default_factory=list)
    handover_to: str | None = None
    handover_name: str = ""
    disable: bool = False
    overlap_seconds: int = 0
    notes: list[str] = field(default_factory=list)
    effective_at: str = ""
    ends_at: str = ""


@dataclass
class LifecycleRequest:
    event_id: str
    kind: str
    user_id: str
    actor_id: str
    before: DirectoryEntry | None = None
    overlap_seconds: int = 0
    effective_at: str = ""


@dataclass
class LifecycleProgress:
    request: LifecycleRequest
    stage: str
    results: dict[str, str] = field(default_factory=dict)


@dataclass
class LifecycleResult:
    request: LifecycleRequest
    plan: LifecyclePlan
    granted: dict[str, str] = field(default_factory=dict)
    removed: dict[str, str] = field(default_factory=dict)
    seconds: float = 0.0


@dataclass
class LifecycleAsk:
    kind: str
    user_id: str
    display_name: str = ""
    title: str = ""
    department: str = ""
    manager_id: str = ""
    group: str = "employees"
    reason: str = ""
    start_date: str = ""
    end_date: str = ""
    effective_date: str = ""


@dataclass
class ScimGroup:
    group_id: str
    display_name: str
    external_id: str = ""
    role: str = ""
    created_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class LiveBinding:
    principal: str
    role: str
    handle: str


@dataclass(frozen=True)
class SodRule:
    rule_id: str
    name: str
    left: str
    right: str
    severity: str = "high"
    rationale: str = ""


@dataclass
class GovernanceFinding:
    fingerprint: str
    kind: str
    severity: str
    action: str
    title: str
    summary: str
    category: str = "access"
    grant_id: str | None = None
    holder_id: str | None = None
    resource_id: str | None = None
    system: str | None = None
    role: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class AccessScanOutcome:
    scan_id: str
    opened: int = 0
    resolved: int = 0
    cleanup: list[str] = field(default_factory=list)


@dataclass
class DriftOutcome:
    close: list[str] = field(default_factory=list)
    repaired: int = 0
    flagged: int = 0
    resolved: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class GovernanceScanReport:
    scan_id: str
    trigger: str
    opened: int = 0
    resolved: int = 0
    cleaned: int = 0
    explained: int = 0
    drift_repaired: int = 0
    drift_flagged: int = 0
    drift_closed: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class ReviewCampaign:
    review_id: str
    deadline: str


@dataclass
class BindingRemoval:
    recommendation_id: str
    actor_id: str
