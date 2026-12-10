POLICY_APPROVER = "policy"


GOVERNANCE_AGENT = "governance-agent"


class Synthetic:
    UUID_PREFIX = "5eed5eed"
    UUID_PATTERN = "5eed5eed-____-0%"
    KEY_PREFIX = "seed-"
    FLAG = "synthetic"


class TestAccounts:
    PREFIXES = ("eval-", "warm-")
    PATTERN = "^(eval|warm)-"
    APPROVER = "eval-manager"
    GROUP = "evaluators"


def is_test_account(user_id: str | None) -> bool:
    return bool(user_id) and str(user_id).startswith(TestAccounts.PREFIXES)


def ticket_reference(ticket_id: str) -> str:
    key = str(ticket_id)
    return f"TKT-{key[-8:] if key.startswith(Synthetic.UUID_PREFIX + '-') else key[:8]}"


def incident_reference(incident_id: str) -> str:
    return f"INC-{str(incident_id)[-8:]}"


class Workflows:
    INGEST = "IngestWorkflow"
    AGENT_RUN = "AgentRunWorkflow"
    RECONCILER = "ReconcilerWorkflow"
    DELETE_DOCUMENT = "DeleteDocumentWorkflow"
    INCIDENT_REPORT = "IncidentReportWorkflow"
    ACCESS_LEASE = "AccessLeaseWorkflow"
    VERIFY_ACCESS = "VerifyAccessWorkflow"
    REVOKE_ACCESS = "RevokeAccessWorkflow"
    JOINER = "JoinerWorkflow"
    MOVER = "MoverWorkflow"
    LEAVER = "LeaverWorkflow"
    APPROVAL_CHAIN = "ApprovalChainWorkflow"
    GOVERNANCE_SCAN = "GovernanceScanWorkflow"
    ACCESS_REVIEW = "AccessReviewWorkflow"
    REMOVE_BINDING = "RemoveBindingWorkflow"


class Activities:
    EXTRACT = "extract_document"
    CHUNK = "chunk_document"
    SELECT_EMBED_QUEUE = "select_embed_queue"
    EMBED = "generate_embeddings"
    PUBLISH = "publish_version"
    MARK_FAILED = "mark_version_failed"
    PURGE = "purge_document"
    RETRIEVE = "retrieve_documents"
    GENERATE = "generate_answer"
    EXECUTE_TOOL = "execute_tool"
    OPEN_APPROVAL = "open_approval"
    APPLY_POLICY = "apply_policy"
    ESCALATE_APPROVAL = "escalate_approval"
    EXPIRE_APPROVAL = "expire_approval"
    CLASSIFY = "classify_request"
    REPORT_INCIDENT = "report_incident"
    CACHE_LOOKUP = "lookup_cached_answer"
    CACHE_STORE = "store_cached_answer"
    FIND_INCONSISTENT = "find_inconsistent_versions"
    REVOKE_ACCESS = "revoke_access"
    VERIFY_ACCESS = "verify_access"
    CHECK_ELIGIBILITY = "check_eligibility"
    ANSWER_CLARIFICATION = "answer_clarification"
    PLAN_LIFECYCLE = "plan_lifecycle"
    DISABLE_ACCOUNT = "disable_account"
    CANCEL_REQUESTS = "cancel_requests"
    REROUTE_APPROVALS = "reroute_approvals"
    CONFIRM_REVOKES = "confirm_revokes"
    HAND_OVER = "hand_over"
    RECORD_PROGRESS = "record_lifecycle_progress"
    FINISH_LIFECYCLE = "finish_lifecycle"
    OPEN_APPROVAL_CHAIN = "open_approval_chain"
    ACTIVATE_STEP = "activate_approval_step"
    ESCALATE_STEP = "escalate_approval_step"
    EXPIRE_CHAIN = "expire_approval_chain"
    SCAN_DRIFT = "scan_drift"
    SCAN_ACCESS = "scan_access"
    EXPLAIN_FINDINGS = "explain_findings"
    FINISH_SCAN = "finish_scan"
    CLOSE_REVIEW = "close_review"
    REMOVE_BINDING = "remove_binding"


ROLE_CHANGE_WORKFLOW_PREFIX = "role-change-"


class Signals:
    APPROVAL = "approval"
    CLOSE_REVIEW = "close_review"


class Queries:
    STATE = "state"


class Errors:
    CORRUPT_DOCUMENT = "CorruptDocumentError"
    PERMISSION_DENIED = "PermissionDeniedError"
    UNKNOWN_TOOL = "UnknownToolError"
    APPROVAL_CHAIN = "ApprovalChainError"


EVENT_LABELS = {
    "governance.scan-started": "Governance scan started",
    "governance.recommended": "Recommendation raised",
    "governance.accepted": "Recommendation accepted",
    "governance.dismissed": "Recommendation dismissed",
    "governance.applied": "Recommendation applied",
    "governance.auto-applied": "Fixed by the governance agent",
    "governance.failed": "Recommendation failed to apply",
    "governance.binding-removed": "Live binding removed",
    "governance.drift.flagged": "Drift flagged",
    "governance.drift.removed": "Leftover binding removed",
    "governance.drift.reapplied": "Missing binding put back",
    "governance.drift.closed": "Grant record closed",
    "review.started": "Access review started",
    "review.decided": "Access review decision",
    "review.closed": "Access review closed",
    "access.provisioned": "Access granted on the live system",
    "access.deprovisioned": "Access removed from the live system",
    "access.revoked": "Access revoked",
    "access.removed-early": "Access ended early",
    "access.kept": "Access kept",
    "approval.opened": "Approval requested",
    "approval.step-routed": "Approval routed to an approver",
    "approval.approved": "Approver approved a request",
    "approval.denied": "Approver denied a request",
    "approval.delegated": "Approval delegated",
    "approval.escalated": "Approval escalated",
    "approval.expired": "Approval expired",
    "approval.auto-approved": "Approved by policy",
    "directory.role-change-requested": "Role change requested",
    "directory.role-change-approved": "Role change approved",
    "directory.role-change-rejected": "Role change rejected",
    "lifecycle.account-disabled": "Account disabled",
    "lifecycle.joiner-started": "Onboarding started",
    "lifecycle.joiner-finished": "Onboarding finished",
    "lifecycle.mover-started": "Role move started",
    "lifecycle.mover-finished": "Role move finished",
    "lifecycle.leaver-started": "Offboarding started",
    "lifecycle.leaver-finished": "Offboarding finished",
    "scim.user-created": "User created by SCIM",
    "scim.user-updated": "User updated by SCIM",
    "scim.user-deleted": "User deleted by SCIM",
    "scim.group-created": "Group created by SCIM",
    "scim.group-deleted": "Group deleted by SCIM",
}
ASSISTANT_LABELS = {
    "agent.retrieve": "Searched the documents",
    "harness.answered-from-sources": "Answered from the documents",
    "harness.refused-ungrounded": "Declined: not in the documents",
    "harness.unsafe-answer-blocked": "Unsafe answer blocked",
    "harness.secrets-redacted": "Secrets removed from an answer",
    "harness.injection-stripped": "Prompt injection removed",
    "harness.copied-passage-retried": "Retried an answer that copied a passage",
    "harness.hollow-answer-retried": "Retried an empty answer",
    "harness.unsupported-number-retried": "Retried an answer with an unsupported number",
    "harness.number-unverified": "Number not found in the sources",
    "harness.declined-by-model": "Model declined to answer",
    "incident.opened": "Incident opened",
    "incident.linked": "Report added to an incident",
    "incident.updated": "Incident updated",
    "incident.resolved": "Incident resolved",
    "tool.create_ticket": "Ticket opened by the assistant",
    "tool.get_ticket_status": "Ticket status checked",
    "tool.request_access": "Access requested through the assistant",
}


def event_name(action: str) -> str:
    known = EVENT_LABELS.get(action) or ASSISTANT_LABELS.get(action)
    if known:
        return known
    words = action.rsplit(".", 1)[-1].replace("-", " ")
    return words[:1].upper() + words[1:]
