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
