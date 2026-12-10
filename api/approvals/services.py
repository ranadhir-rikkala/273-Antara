from typing import Any

from api.approvals.ports import DelegationBook, Notifier, People
from common.models import DirectoryEntry, UserContext
from common.names import is_test_account

APPROVER_GROUPS = frozenset({"managers", "security-leads"})
MAX_DAYS = 30
NOTICE = "approval"
APPROVALS_LINK = "#approvals"


class DelegationError(Exception):
    pass


def _shared(user: UserContext, person: DirectoryEntry) -> bool:
    return bool(APPROVER_GROUPS.intersection(user.groups).intersection(person.groups))


def _same_side(user_id: str, other_id: str) -> bool:
    return is_test_account(user_id) == is_test_account(other_id)


def _peer(user: UserContext, person: DirectoryEntry | None) -> bool:
    return (
        person is not None
        and person.active
        and person.user_id != user.user_id
        and _same_side(user.user_id, person.user_id)
        and _shared(user, person)
    )


async def _name(people: People, user_id: str) -> str:
    person = await people.get(user_id)
    return person.display_name if person else user_id


async def acting_for(user: UserContext, book: DelegationBook) -> list[str]:
    return [entry["delegator_id"] for entry in await book.acting_for(user.user_id)]


async def delegation_view(user: UserContext, book: DelegationBook, people: People) -> dict[str, Any]:
    current = await book.current(user.user_id)
    if current is not None:
        current = {**current, "delegate_name": await _name(people, current["delegate_id"])}
    acting = [
        {**entry, "delegator_name": await _name(people, entry["delegator_id"])}
        for entry in await book.acting_for(user.user_id)
    ]
    peers = [
        {"user_id": person.user_id, "display_name": person.display_name, "title": person.title}
        for person in await people.all()
        if _peer(user, person)
    ]
    return {"delegation": current, "acting_for": acting, "peers": peers}


async def hand_over(
    user: UserContext,
    book: DelegationBook,
    people: People,
    notifier: Notifier,
    delegate_id: str,
    days: int,
    reason: str,
) -> dict[str, Any]:
    if not APPROVER_GROUPS.intersection(user.groups):
        raise DelegationError("Only approvers can hand over their approvals")
    if delegate_id == user.user_id:
        raise DelegationError("Pick someone other than yourself")
    if not _same_side(user.user_id, delegate_id):
        raise DelegationError("Test accounts and real people cannot hand approvals to each other")
    delegate = await people.get(delegate_id)
    if not _peer(user, delegate):
        name = delegate.display_name if delegate else delegate_id
        raise DelegationError(f"{name} cannot approve the requests you approve")
    if not 1 <= days <= MAX_DAYS:
        raise DelegationError(f"Hand over for 1 to {MAX_DAYS} days")
    if delegate_id in await acting_for(user, book):
        raise DelegationError(f"{delegate.display_name} already handed their approvals to you")
    handed = await book.hand_over(user.user_id, delegate_id, reason.strip(), days)
    me = await _name(people, user.user_id)
    await notifier.notify(
        (delegate_id,),
        NOTICE,
        f"{me} handed you their approvals for {days} day{'' if days == 1 else 's'}",
        reason.strip(),
        APPROVALS_LINK,
    )
    return {**handed, "delegate_name": delegate.display_name}


async def end_hand_over(user: UserContext, book: DelegationBook) -> bool:
    return await book.end(user.user_id)
