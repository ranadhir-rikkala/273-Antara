import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from agent import routing
from common.models import (
    AccessScanOutcome,
    DirectoryEntry,
    DriftOutcome,
    GovernanceFinding,
    GovernanceScanReport,
    LiveBinding,
    Provisioning,
    Resource,
    SodRule,
)
from common.names import GOVERNANCE_AGENT, is_test_account
from governance.ports import (
    AuditLog,
    BindingConnector,
    Catalog,
    ChatModel,
    Directory,
    DriftStore,
    Explanations,
    Inbox,
    Notifier,
    Row,
    ScanLog,
    ScanStore,
)

ACCESS = "access"
DRIFT = "drift"
OPEN = "OPEN"
AUTO_APPLIED = "AUTO_APPLIED"
DISMISSED = "DISMISSED"
ACCEPTED = "ACCEPTED"
SEVERITY = {"high": "high", "medium": "medium", "low": "low"}
LOWER = {"high": "medium", "medium": "low", "low": "low"}
LEVELS = {"read": frozenset({"read", "write"}), "write": frozenset({"write"}), "any": frozenset({"read", "write"})}
UNOWNED = ("", "managers")
MAX_EXPLANATION = 480
NUMBER = re.compile(r"\d+")
LINK = "#governance"
NOTICE_KIND = "access"
SECURITY_LEADS = "security-leads"
EXPLAIN_PROMPT = (
    "You explain an access-governance finding to a busy manager. Rewrite the facts in plain English in at most "
    "two short sentences. Use only the facts given. Do not suggest any action other than the one given. Do not add "
    "names, numbers or dates that are not in the facts."
)
ACTION_WORDS = {
    "revoke": "remove the access",
    "downgrade": "change the access to read",
    "remind": "remind the holder that the access is ending",
    "acknowledge": "acknowledge it and assign a new owner",
    "remove-binding": "remove the binding or record it as a known exception",
    "cleanup": "remove the expired access",
    "reapply": "put the approved access back",
    "close": "close the grant record",
}


@dataclass(frozen=True)
class Policy:
    unused_days: int = 30
    expiring_days: int = 3
    cleanup_grace: timedelta = timedelta(minutes=5)
    suppress_for: timedelta = timedelta(days=1)
    cleanup_limit: int = 50


@dataclass
class Context:
    people: dict[str, DirectoryEntry]
    by_name: dict[str, Resource]
    now: datetime
    policy: Policy
    used: Mapping[str, datetime] = field(default_factory=dict)


def _name(ctx: Context, user_id: str | None) -> str:
    person = ctx.people.get(user_id or "")
    return person.display_name if person else (user_id or "someone")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _ago(delta: timedelta) -> str:
    days = delta.days
    if days >= 1:
        return f"{days} day{'s' if days != 1 else ''}"
    hours = int(delta.total_seconds() // 3600)
    if hours >= 1:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    return f"{max(1, int(delta.total_seconds() // 60))} minutes"


def _finding(grant: Row, ctx: Context, kind: str, severity: str, action: str, title: str, summary: str, **evidence):
    resource = ctx.by_name.get(grant["system"])
    return GovernanceFinding(
        fingerprint=f"{kind}:{grant['grant_id']}",
        kind=kind,
        severity=severity,
        action=action,
        title=title,
        summary=summary,
        grant_id=grant["grant_id"],
        holder_id=grant["requester_id"],
        resource_id=resource.resource_id if resource else None,
        system=grant["system"],
        role=grant["role"],
        evidence={
            "holder": _name(ctx, grant["requester_id"]),
            "resource": grant["system"],
            "role": grant["role"],
            "granted_at": _iso(grant.get("granted_at")),
            "expires_at": _iso(grant.get("expires_at")),
            **evidence,
        },
    )


def _risk(ctx: Context, grant: Row) -> str:
    resource = ctx.by_name.get(grant["system"])
    return SEVERITY.get(resource.risk, "medium") if resource else "medium"


def expired_lease(grant: Row, ctx: Context) -> GovernanceFinding | None:
    expires = grant.get("expires_at")
    if expires is None or expires > ctx.now - ctx.policy.cleanup_grace:
        return None
    who, overdue = _name(ctx, grant["requester_id"]), ctx.now - expires
    return _finding(
        grant,
        ctx,
        "expired-lease",
        "low",
        "cleanup",
        f"{who}'s {grant['role']} access to {grant['system']} outlived its lease",
        f"The lease ended {_ago(overdue)} ago but the access was still in place, so the agent removed it.",
        overdue_minutes=int(overdue.total_seconds() // 60),
    )


def orphaned_holder(grant: Row, ctx: Context) -> GovernanceFinding | None:
    holder = ctx.people.get(grant["requester_id"])
    if holder is not None and holder.active:
        return None
    state = "has left the company" if holder else "is no longer in the directory"
    return _finding(
        grant,
        ctx,
        "orphaned-holder",
        "high",
        "revoke",
        f"{_name(ctx, grant['requester_id'])} still holds {grant['role']} access to {grant['system']}",
        f"The holder {state}, so nobody should be using this access.",
        holder_state=state,
    )


def eligibility(grant: Row, ctx: Context) -> GovernanceFinding | None:
    resource = ctx.by_name.get(grant["system"])
    holder = ctx.people.get(grant["requester_id"])
    if resource is None or routing.eligible(holder, resource, grant["role"]):
        return None
    who = _name(ctx, grant["requester_id"])
    department = holder.department if holder else ""
    facts = {"department": department, "audience": routing.audience(resource, grant["role"])}
    if grant["role"] == "write" and routing.eligible(holder, resource, "read"):
        return _finding(
            grant,
            ctx,
            "excessive-privilege",
            "medium",
            "downgrade",
            f"{who} has write access to {resource.name} where read is enough",
            f"Write access to {resource.name} is for {facts['audience']}; {who} works in "
            f"{department or 'no department'}, which is cleared for read only.",
            **facts,
        )
    return _finding(
        grant,
        ctx,
        "no-longer-eligible",
        _risk(ctx, grant),
        "revoke",
        f"{who} holds {grant['role']} access to {resource.name} past need",
        f"{resource.name} {grant['role']} access is for {facts['audience']}, and {who} no longer qualifies.",
        **facts,
    )


def unused(grant: Row, ctx: Context) -> GovernanceFinding | None:
    granted = grant.get("granted_at")
    window = timedelta(days=ctx.policy.unused_days)
    last = ctx.used.get(grant["grant_id"])
    if granted is None or ctx.now - granted < window or (last is not None and ctx.now - last < window):
        return None
    who = _name(ctx, grant["requester_id"])
    since = (
        f"last used {_ago(ctx.now - last)} ago"
        if last
        else f"never used since it was granted {_ago(ctx.now - granted)} ago"
    )
    return _finding(
        grant,
        ctx,
        "unused",
        LOWER[_risk(ctx, grant)],
        "revoke",
        f"{who} has not used {grant['role']} access to {grant['system']} in {ctx.policy.unused_days} days",
        f"The access was {since}.",
        last_used_at=_iso(last),
        unused_days=ctx.policy.unused_days,
    )


def expiring(grant: Row, ctx: Context) -> GovernanceFinding | None:
    expires = grant.get("expires_at")
    if expires is None or expires <= ctx.now or expires - ctx.now > timedelta(days=ctx.policy.expiring_days):
        return None
    who = _name(ctx, grant["requester_id"])
    return _finding(
        grant,
        ctx,
        "expiring-soon",
        "low",
        "remind",
        f"{who}'s {grant['role']} access to {grant['system']} ends in {_ago(expires - ctx.now)}",
        f"If {who} still needs it, they should ask again before it ends; otherwise nothing needs to happen.",
    )


def parse(entitlement: str) -> tuple[str, str, str]:
    kind, _, rest = entitlement.partition(":")
    target, _, level = rest.partition(":")
    return kind, target, level or "any"


def approves(person: DirectoryEntry, resource: Resource) -> bool:
    return person.user_id == resource.owner_id or (
        resource.owner_group not in UNOWNED and resource.owner_group in person.groups
    )


def holds(entitlement: str, person: DirectoryEntry, grants: Sequence[Row], ctx: Context) -> list[Row] | bool:
    kind, target, level = parse(entitlement)
    resource = next((item for item in ctx.by_name.values() if item.resource_id == target), None)
    if kind == "grant":
        return [
            grant
            for grant in grants
            if resource and grant["system"] == resource.name and grant["role"] in LEVELS.get(level, LEVELS["any"])
        ]
    if kind == "group":
        return target in person.groups
    if kind == "approver":
        return bool(resource and approves(person, resource))
    return False


def describe(entitlement: str, ctx: Context) -> str:
    kind, target, level = parse(entitlement)
    resource = next((item for item in ctx.by_name.values() if item.resource_id == target), None)
    label = resource.name if resource else target
    if kind == "grant":
        return f"{'any' if level == 'any' else level} access to {label}"
    if kind == "group":
        return f"membership of {target}"
    return f"approving access to {label}"


def conflicts(person: DirectoryEntry, grants: Sequence[Row], rules: Sequence[SodRule], ctx: Context):
    found = []
    for rule in rules:
        left, right = holds(rule.left, person, grants, ctx), holds(rule.right, person, grants, ctx)
        if not left or not right:
            continue
        sides = [side for side in (right, left) if isinstance(side, list)]
        target = max(sides[0], key=lambda grant: grant.get("granted_at") or ctx.now) if sides else None
        evidence = {
            "rule": rule.name,
            "rationale": rule.rationale,
            "left": describe(rule.left, ctx),
            "right": describe(rule.right, ctx),
            "conflicting_grants": [g["grant_id"] for side in sides for g in side],
        }
        title = f"{person.display_name} combines {describe(rule.left, ctx)} and {describe(rule.right, ctx)}"
        if target is None:
            found.append(
                GovernanceFinding(
                    f"sod:{rule.rule_id}:{person.user_id}",
                    "sod-conflict",
                    SEVERITY.get(rule.severity, "high"),
                    "acknowledge",
                    title,
                    f"{rule.rationale} No single grant causes it, so a security lead should split the duties.",
                    holder_id=person.user_id,
                    evidence={"holder": person.display_name, **evidence},
                )
            )
            continue
        finding = _finding(
            target,
            ctx,
            "sod-conflict",
            SEVERITY.get(rule.severity, "high"),
            "revoke",
            title,
            f"{rule.rationale} Removing {target['role']} access to {target['system']} breaks the conflict.",
            **evidence,
        )
        finding.fingerprint = f"sod:{rule.rule_id}:{person.user_id}:{target['grant_id']}"
        found.append(finding)
    return found


def orphaned_owners(resources: Sequence[Resource], ctx: Context) -> list[GovernanceFinding]:
    found = []
    for resource in resources:
        owner = ctx.people.get(resource.owner_id) if resource.owner_id else None
        if not resource.owner_id or (owner is not None and owner.active):
            continue
        state = "has left the company" if owner else "is not in the directory"
        found.append(
            GovernanceFinding(
                f"owner:{resource.resource_id}:{resource.owner_id}",
                "orphaned-owner",
                "medium",
                "acknowledge",
                f"{resource.name} has no active owner",
                f"Its owner {_name(ctx, resource.owner_id)} {state}, so nobody answers for who holds it.",
                holder_id=resource.owner_id,
                resource_id=resource.resource_id,
                system=resource.name,
                evidence={"owner": _name(ctx, resource.owner_id), "owner_state": state, "resource": resource.name},
            )
        )
    return found


GRANT_RULES: tuple[Callable[[Row, Context], GovernanceFinding | None], ...] = (eligibility, unused, expiring)


def recommend(
    people: Sequence[DirectoryEntry],
    resources: Sequence[Resource],
    grants: Sequence[Row],
    used: Mapping[str, datetime],
    rules: Sequence[SodRule],
    now: datetime,
    policy: Policy,
) -> list[GovernanceFinding]:
    ctx = Context({p.user_id: p for p in people}, {r.name: r for r in resources}, now, policy, used)
    findings: list[GovernanceFinding] = []
    live: list[Row] = []
    for grant in grants:
        ended = expired_lease(grant, ctx)
        if ended:
            findings.append(ended)
            continue
        if grant.get("expires_at") is not None and grant["expires_at"] <= now:
            continue
        orphan = orphaned_holder(grant, ctx)
        if orphan:
            findings.append(orphan)
            continue
        live.append(grant)
        findings += [found for rule in GRANT_RULES if (found := rule(grant, ctx))]
    for person in ctx.people.values():
        if person.active:
            mine = [grant for grant in live if grant["requester_id"] == person.user_id]
            findings += conflicts(person, mine, rules, ctx)
    return findings + orphaned_owners(resources, ctx)


def suppressed(entry: tuple[str, datetime | None] | None, now: datetime, policy: Policy) -> bool:
    if entry is None:
        return False
    status, decided = entry
    if status == DISMISSED:
        return True
    return status in (ACCEPTED, AUTO_APPLIED) and decided is not None and now - decided < policy.suppress_for


def _detail(finding: GovernanceFinding, recommendation_id: str) -> dict[str, Any]:
    return {
        "recommendation_id": recommendation_id,
        "kind": finding.kind,
        "grant_id": finding.grant_id,
        "holder_id": finding.holder_id,
        "resource_id": finding.resource_id,
    }


async def scan_access(
    store: ScanStore,
    people: Directory,
    catalog: Catalog,
    audit: AuditLog,
    trigger: str,
    now: datetime,
    policy: Policy,
) -> AccessScanOutcome:
    scan_id = await store.start_scan(trigger)
    findings = recommend(
        await people.all(),
        await catalog.all(),
        [grant for grant in await store.open_grants() if not is_test_account(grant.get("requester_id"))],
        await store.last_used(),
        await store.sod_rules(),
        now,
        policy,
    )
    already = await store.open_fingerprints(ACCESS)
    history = await store.history(ACCESS)
    outcome = AccessScanOutcome(scan_id)
    for finding in findings:
        if finding.fingerprint in already or suppressed(history.get(finding.fingerprint), now, policy):
            continue
        if finding.action == "cleanup":
            if len(outcome.cleanup) >= policy.cleanup_limit:
                continue
            recommendation_id = await store.add(finding, AUTO_APPLIED, scan_id)
            outcome.cleanup.append(str(finding.grant_id))
            await audit.record(GOVERNANCE_AGENT, "governance.auto-applied", _detail(finding, str(recommendation_id)))
            continue
        recommendation_id = await store.add(finding, OPEN, scan_id)
        if recommendation_id:
            outcome.opened += 1
            await audit.record(GOVERNANCE_AGENT, "governance.recommended", _detail(finding, recommendation_id))
    current = {finding.fingerprint for finding in findings}
    outcome.resolved = await store.resolve([key for print_, key in already.items() if print_ not in current])
    return outcome


def _drift(resource: Resource, kind: str, severity: str, action: str, title: str, summary: str, **facts):
    return GovernanceFinding(
        fingerprint="",
        kind=kind,
        severity=severity,
        action=action,
        title=title,
        summary=summary,
        category=DRIFT,
        resource_id=resource.resource_id,
        system=resource.name,
        evidence={"resource": resource.name, "connector": resource.connector, "locator": resource.locator, **facts},
    )


def _matches(row: Row, resource: Resource, binding: LiveBinding) -> bool:
    return (row["connector"], row["locator"], row["principal"], row["role"]) == (
        resource.connector,
        resource.locator,
        binding.principal,
        binding.role,
    )


class DriftScan:
    def __init__(self, store: DriftStore, audit: AuditLog, now: datetime, policy: Policy) -> None:
        self.store = store
        self.audit = audit
        self.now = now
        self.policy = policy
        self.outcome = DriftOutcome()

    async def record(self, finding: GovernanceFinding, status: str, action: str) -> str | None:
        recommendation_id = await self.store.add(finding, status, None)
        detail = {**finding.evidence, "recommendation_id": recommendation_id, "grant_id": finding.grant_id}
        await self.audit.record(GOVERNANCE_AGENT, f"governance.drift.{action}", detail)
        return recommendation_id

    async def missing(self, resource: Resource, grant: Row, connector: BindingConnector, ctx: Context) -> None:
        provisioning = Provisioning(
            grant["grant_id"], resource.connector, resource.locator, grant["principal"], grant["role"]
        )
        if await connector.check(provisioning):
            return
        holder = ctx.people.get(grant["requester_id"])
        live = grant.get("expires_at") is None or grant["expires_at"] > self.now
        keep = live and holder is not None and holder.active and routing.eligible(holder, resource, grant["role"])
        who = _name(ctx, grant["requester_id"])
        finding = _drift(
            resource,
            "drift-missing",
            SEVERITY.get(resource.risk, "medium"),
            "reapply" if keep else "close",
            f"{who}'s approved {grant['role']} access to {resource.name} was missing on the live system",
            (
                "Someone removed the binding outside Antara, so the agent put the approved access back."
                if keep
                else "The binding is gone and the access is no longer needed, so the agent closed the grant record."
            ),
            holder=who,
            principal=grant["principal"],
            role=grant["role"],
        )
        finding.fingerprint = f"drift-missing:{grant['grant_id']}"
        finding.grant_id, finding.holder_id, finding.role = grant["grant_id"], grant["requester_id"], grant["role"]
        if keep:
            await connector.grant(provisioning)
            self.outcome.repaired += 1
            await self.record(finding, AUTO_APPLIED, "reapplied")
            return
        self.outcome.close.append(grant["grant_id"])
        await self.record(finding, AUTO_APPLIED, "closed")

    async def unknown(
        self,
        resource: Resource,
        binding: LiveBinding,
        connector: BindingConnector,
        ended: Sequence[Row],
        known: dict[str, str],
        history: dict[str, tuple[str, datetime | None]],
    ) -> str | None:
        ours = any(_matches(row, resource, binding) for row in ended)
        holder = binding.principal
        if ours:
            finding = _drift(
                resource,
                "drift-orphan",
                "low",
                "remove-binding",
                f"{holder} still had {binding.role} access to {resource.name} after Antara's grant ended",
                "Antara made this binding and its grant has ended, so the agent removed it.",
                principal=holder,
                role=binding.role,
                binding=binding.handle,
            )
            finding.fingerprint = f"drift-orphan:{resource.resource_id}:{holder}:{binding.role}"
            finding.role = binding.role
            await connector.unbind(resource.locator, binding)
            self.outcome.repaired += 1
            await self.record(finding, AUTO_APPLIED, "removed")
            return None
        fingerprint = f"drift-unknown:{resource.resource_id}:{holder}:{binding.role}"
        if fingerprint in known or suppressed(history.get(fingerprint), self.now, self.policy):
            return fingerprint
        finding = _drift(
            resource,
            "drift-unknown",
            SEVERITY.get(resource.risk, "medium"),
            "remove-binding",
            f"{holder} has {binding.role} access to {resource.name} that Antara never granted",
            "The binding was added outside Antara. Remove it, or dismiss it as a known exception with a reason.",
            principal=holder,
            role=binding.role,
            binding=binding.handle,
        )
        finding.fingerprint, finding.role = fingerprint, binding.role
        if await self.record(finding, OPEN, "flagged"):
            self.outcome.flagged += 1
        return fingerprint


async def detect_drift(
    store: DriftStore,
    people: Directory,
    catalog: Catalog,
    connectors: Mapping[str, BindingConnector],
    audit: AuditLog,
    now: datetime,
    policy: Policy,
) -> DriftOutcome:
    resources = await catalog.all()
    ctx = Context({p.user_id: p for p in await people.all()}, {r.name: r for r in resources}, now, policy)
    recorded = [grant for grant in await store.open_grants() if grant.get("connector") and grant.get("principal")]
    ended = await store.ended_bindings()
    known = await store.open_fingerprints(DRIFT)
    history = await store.history(DRIFT)
    scan = DriftScan(store, audit, now, policy)
    seen: set[str] = set()
    scanned: set[str] = set()
    for resource in resources:
        connector = connectors.get(resource.connector)
        if connector is None or not resource.locator:
            continue
        try:
            found = await connector.bindings(resource.locator)
            mine = [
                grant
                for grant in recorded
                if (grant["connector"], grant["locator"]) == (resource.connector, resource.locator)
            ]
            for grant in mine:
                if not any(b.principal == grant["principal"] and b.role == grant["role"] for b in found):
                    await scan.missing(resource, grant, connector, ctx)
            for binding in found:
                if any(g["principal"] == binding.principal and g["role"] == binding.role for g in mine):
                    continue
                fingerprint = await scan.unknown(resource, binding, connector, ended, known, history)
                if fingerprint:
                    seen.add(fingerprint)
            scanned.add(resource.resource_id)
        except Exception as error:
            scan.outcome.errors.append(f"{resource.resource_id}: {error}")
    stale = [key for print_, key in known.items() if print_ not in seen and print_.split(":")[1] in scanned]
    scan.outcome.resolved = await store.resolve(stale)
    return scan.outcome


def grounded(text: str, facts: Mapping[str, Any]) -> bool:
    if not text or len(text) > MAX_EXPLANATION:
        return False
    allowed = set(NUMBER.findall(json.dumps(facts, default=str)))
    return set(NUMBER.findall(text)) <= allowed


async def phrase(row: Row, model: ChatModel) -> tuple[str, str]:
    facts = {
        "finding": row["title"],
        "detail": row["summary"],
        "action": ACTION_WORDS.get(row["action"], row["action"]),
        **row.get("evidence", {}),
    }
    messages = [
        {"role": "system", "content": EXPLAIN_PROMPT},
        {"role": "user", "content": json.dumps(facts, default=str)},
    ]
    try:
        text = (await model.generate(messages)).strip()
    except Exception:
        return row["summary"], "template"
    return (text, "model") if grounded(text, facts) else (row["summary"], "template")


async def explain(store: Explanations, model: ChatModel, limit: int) -> int:
    phrased = 0
    for row in await store.unexplained(limit):
        text, by = await phrase(row, model)
        await store.explain(row["recommendation_id"], text, by)
        phrased += by == "model"
    return phrased


async def finish(log: ScanLog, notifier: Notifier, report: GovernanceScanReport) -> None:
    stats = {
        "opened": report.opened,
        "resolved": report.resolved,
        "cleaned": report.cleaned,
        "explained": report.explained,
        "drift_repaired": report.drift_repaired,
        "drift_flagged": report.drift_flagged,
        "drift_closed": report.drift_closed,
        "errors": report.errors,
    }
    await log.finish_scan(report.scan_id, stats)
    fresh = report.opened + report.drift_flagged
    if fresh:
        await notifier.notify_group(
            SECURITY_LEADS,
            NOTICE_KIND,
            f"Governance agent: {fresh} new finding{'s' if fresh != 1 else ''} to review",
            f"{report.opened} access recommendations and {report.drift_flagged} drift findings are waiting. "
            f"{report.cleaned} expired grants and {report.drift_repaired} drifted bindings were fixed automatically.",
            LINK,
        )


async def remove_flagged(
    recommendation_id: str,
    store: Inbox,
    catalog: Catalog,
    connectors: Mapping[str, BindingConnector],
    audit: AuditLog,
    actor_id: str,
) -> dict[str, Any]:
    row = await store.find(recommendation_id)
    if row is None or row["action"] != "remove-binding":
        return {"removed": False, "reason": "That finding is not a binding to remove"}
    resource = next((item for item in await catalog.all() if item.resource_id == row["resource_id"]), None)
    connector = connectors.get(resource.connector) if resource else None
    if resource is None or connector is None:
        return {"removed": False, "reason": "There is no live connector for this resource"}
    evidence = row["evidence"]
    binding = LiveBinding(evidence["principal"], evidence["role"], evidence["binding"])
    removed = await connector.unbind(resource.locator, binding)
    outcome = {
        "removed": removed,
        "resource_id": resource.resource_id,
        "principal": binding.principal,
        "role": binding.role,
    }
    await audit.record(actor_id, "governance.binding-removed", {"recommendation_id": recommendation_id, **outcome})
    return outcome
