from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from common.models import DirectoryEntry, Resource, UserContext
from governance.inbox import (
    MANAGERS,
    MIN_REASON,
    GovernanceConflictError,
    GovernanceError,
    GovernanceForbiddenError,
    GovernanceNotFoundError,
    is_admin,
    manages,
    sees_all,
)
from governance.ports import AuditLog, Catalog, Directory, GrantLedger, Notifier, Reviews, Row

DECISIONS = ("keep", "revoke", "read")
MIN_DAYS, MAX_DAYS = 1, 90
MIN_NAME, MAX_NAME = 3, 120
LIMIT = 50
DEADLINE = "deadline"
LINK = "#governance"
NOTICE_KIND = "access"
SECURITY_LEADS = "security-leads"


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def reviewer_for(holder: DirectoryEntry, people: Mapping[str, DirectoryEntry]) -> str | None:
    manager = people.get(holder.manager_id or "")
    if manager is None or not manager.active or manager.user_id == holder.user_id or MANAGERS not in manager.groups:
        return None
    return manager.user_id


def may_decide(user: UserContext, item: Row, people: Mapping[str, DirectoryEntry]) -> bool:
    if item["holder_id"] == user.user_id:
        return False
    return is_admin(user) or manages(user, item["holder_id"], people)


def sees(user: UserContext, item: Row, people: Mapping[str, DirectoryEntry]) -> bool:
    return sees_all(user) or manages(user, item["holder_id"], people)


def progress(items: Sequence[Row]) -> dict[str, int]:
    counts = Counter(item["decision"] or "pending" for item in items)
    return {
        "total": len(items),
        "decided": len(items) - counts["pending"],
        "pending": counts["pending"],
        **{decision: counts[decision] for decision in DECISIONS},
    }


def _review(row: Row) -> Row:
    return {key: _iso(value) for key, value in row.items()}


def _item(item: Row, user: UserContext, people: Mapping[str, DirectoryEntry]) -> Row:
    holder, reviewer = people.get(item["holder_id"]), people.get(item.get("reviewer_id") or "")
    return {
        **{key: _iso(value) for key, value in item.items()},
        "holder_name": holder.display_name if holder else item["holder_id"],
        "department": holder.department if holder else "",
        "reviewer_name": reviewer.display_name if reviewer else "Security leads",
        "can_decide": item["decision"] is None and may_decide(user, item, people),
    }


async def start(
    user: UserContext,
    name: str,
    department: str | None,
    days: int,
    auto_revoke: bool,
    people: Directory,
    catalog: Catalog,
    ledger: GrantLedger,
    store: Reviews,
    audit: AuditLog,
    notifier: Notifier,
    now: datetime,
) -> Row:
    if not is_admin(user):
        raise GovernanceForbiddenError("Only security leads start access reviews")
    if not MIN_NAME <= len(name.strip()) <= MAX_NAME:
        raise GovernanceError("Give the review a short name, like 'Q4 finance access'")
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise GovernanceError(f"The deadline must be {MIN_DAYS} to {MAX_DAYS} days away")
    directory = {entry.user_id: entry for entry in await people.all()}
    by_name: dict[str, Resource] = {resource.name: resource for resource in await catalog.all()}
    items = []
    for grant in await ledger.open_grants():
        holder = directory.get(grant["requester_id"])
        live = grant.get("expires_at") is None or grant["expires_at"] > now
        if not live or holder is None or (department and holder.department != department):
            continue
        resource = by_name.get(grant["system"])
        items.append(
            {
                "grant_id": grant["grant_id"],
                "holder_id": holder.user_id,
                "reviewer_id": reviewer_for(holder, directory),
                "system": grant["system"],
                "role": grant["role"],
                "resource_id": resource.resource_id if resource else None,
                "granted_at": grant.get("granted_at"),
                "expires_at": grant.get("expires_at"),
            }
        )
    if not items:
        raise GovernanceError("Nobody in that scope holds live access, so there is nothing to review")
    deadline = now + timedelta(days=days)
    review_id = await store.create_review(name.strip(), department or None, user.user_id, deadline, auto_revoke, items)
    detail = {"review_id": review_id, "name": name.strip(), "items": len(items), "deadline": deadline.isoformat()}
    await audit.record(user.user_id, "review.started", {**detail, "department": department, "auto_revoke": auto_revoke})
    load = Counter(item["reviewer_id"] for item in items)
    ending = "unreviewed access is removed then" if auto_revoke else "unreviewed access is reported then"
    for reviewer, count in load.items():
        title = f"Access review: {count} grant{'s' if count != 1 else ''} to certify"
        body = f"{name.strip()} closes on {deadline.date().isoformat()}; {ending}."
        if reviewer:
            await notifier.notify([reviewer], NOTICE_KIND, title, body, LINK)
        else:
            await notifier.notify_group(
                SECURITY_LEADS, NOTICE_KIND, title, f"{body} These people have no manager.", LINK
            )
    return {"review_id": review_id, "deadline": deadline.isoformat(), "items": len(items)}


async def campaigns(user: UserContext, store: Reviews, people: Directory) -> list[Row]:
    if not (sees_all(user) or MANAGERS in user.groups):
        raise GovernanceForbiddenError("Access reviews are for security leads, managers and auditors")
    directory = {entry.user_id: entry for entry in await people.all()}
    shown = []
    for review in await store.reviews(LIMIT):
        items = [item for item in await store.items(review["review_id"]) if sees(user, item, directory)]
        if not items and not sees_all(user):
            continue
        mine = [item for item in items if item["decision"] is None and may_decide(user, item, directory)]
        shown.append({**_review(review), "progress": progress(items), "waiting_on_me": len(mine)})
    return shown


async def _visible(user: UserContext, review_id: str, store: Reviews, people: Directory):
    directory = {entry.user_id: entry for entry in await people.all()}
    review = await store.review(review_id)
    items = [item for item in await store.items(review_id) if sees(user, item, directory)] if review else []
    if review is None or (not items and not sees_all(user)):
        raise GovernanceNotFoundError("That access review does not exist")
    return review, items, directory


async def campaign(user: UserContext, review_id: str, store: Reviews, people: Directory) -> Row:
    review, items, directory = await _visible(user, review_id, store, people)
    return {
        "review": {**_review(review), "progress": progress(items)},
        "items": [_item(item, user, directory) for item in items],
        "can_close": is_admin(user) and review["status"] == "OPEN",
    }


async def decide(
    user: UserContext,
    review_id: str,
    item_ids: Sequence[str],
    decision: str,
    note: str,
    store: Reviews,
    people: Directory,
    audit: AuditLog,
) -> list[Row]:
    if decision not in DECISIONS:
        raise GovernanceError("Choose keep, revoke or read")
    if decision != "keep" and len(note.strip()) < MIN_REASON:
        raise GovernanceError("Say briefly why; the person is told when their access changes")
    review, items, directory = await _visible(user, review_id, store, people)
    if review["status"] != "OPEN":
        raise GovernanceConflictError("This review is closed")
    by_id = {item["item_id"]: item for item in items}
    chosen = [by_id.get(item_id) for item_id in dict.fromkeys(item_ids)]
    if not chosen or any(item is None for item in chosen):
        raise GovernanceNotFoundError("Pick grants from this review")
    if any(not may_decide(user, item, directory) for item in chosen):
        raise GovernanceForbiddenError("You can certify your team's access, but never your own")
    if decision == "read" and any(item["role"] != "write" or not item["resource_id"] for item in chosen):
        raise GovernanceError("Only write access to a catalog resource can be changed to read")
    recorded = []
    for item in chosen:
        if await store.record_decision(item["item_id"], decision, user.user_id, note.strip()):
            recorded.append({**item, "decision": decision})
            detail = {"review_id": review_id, "item_id": item["item_id"], "grant_id": item["grant_id"]}
            await audit.record(user.user_id, "review.decided", {**detail, "decision": decision, "note": note.strip()})
    return recorded


async def applied(item: Row, outcome: str, store: Reviews) -> None:
    await store.set_outcome(item["item_id"], outcome)


async def request_close(user: UserContext, review_id: str, store: Reviews) -> Row:
    if not is_admin(user):
        raise GovernanceForbiddenError("Only security leads close access reviews")
    review = await store.review(review_id)
    if review is None:
        raise GovernanceNotFoundError("That access review does not exist")
    if review["status"] != "OPEN":
        raise GovernanceConflictError("This review is already closed")
    return review


async def close(review_id: str, closed_by: str, store: Reviews, audit: AuditLog, notifier: Notifier) -> list[str]:
    review = await store.review(review_id)
    if review is None or review["status"] != "OPEN":
        return []
    items = await store.items(review_id)
    pending = [item for item in items if item["decision"] is None]
    removed: list[str] = []
    for item in pending:
        if review["auto_revoke"] and await store.record_decision(item["item_id"], "revoke", DEADLINE, "Not reviewed"):
            await store.set_outcome(item["item_id"], "revoked: not reviewed by the deadline")
            removed.append(item["grant_id"])
        elif not review["auto_revoke"]:
            await store.set_outcome(item["item_id"], "not reviewed")
    await store.close_review(review_id, closed_by)
    final = progress(
        [{**item, "decision": "revoke" if item["grant_id"] in removed else item["decision"]} for item in items]
    )
    stats = {"review_id": review_id, "revoked_unreviewed": len(removed), **final}
    await audit.record(closed_by, "review.closed", stats)
    for item in pending:
        if item["grant_id"] in removed:
            await notifier.notify(
                [item["holder_id"]],
                NOTICE_KIND,
                f"Your {item['role']} access to {item['system']} was removed",
                f"Nobody certified it in the access review '{review['name']}' before its deadline. Ask again if you "
                "still need it.",
                "#catalog",
            )
    await notifier.notify(
        [review["created_by"]],
        NOTICE_KIND,
        f"Access review closed: {review['name']}",
        f"{final['keep']} kept, {final['read']} changed to read, {final['revoke']} revoked "
        f"({len(removed)} because nobody reviewed them).",
        LINK,
    )
    return removed
