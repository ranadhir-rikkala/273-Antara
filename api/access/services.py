from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from api.access.ports import Grants, People, Resources, Row
from api.catalog import services as catalog
from api.services import can_decide
from common.models import AgentRunRequest, DirectoryEntry, Resource, UserContext

OVERSEERS = frozenset({"security-leads", "auditors", "executives"})
ADMINS = frozenset({"security-leads"})
DESK = "service-desk"
MANAGERS = "managers"
MIN_REASON = 5
CONSOLE = "https://console.cloud.google.com"
SETTLED = frozenset({"APPROVED", "GRANTED"})


class AccessError(Exception):
    pass


class AccessForbiddenError(AccessError):
    pass


class AccessNotFoundError(AccessError):
    pass


def console_url(resource: Resource) -> str:
    parts = resource.locator.split("/")
    if resource.connector == "gcs":
        return f"{CONSOLE}/storage/browser/{resource.locator};tab=permissions"
    if resource.connector == "bigquery":
        project, dataset, table = parts
        return f"{CONSOLE}/bigquery?project={project}&ws=!1m5!1m4!4m3!1s{project}!2s{dataset}!3s{table}"
    if resource.connector == "compute":
        project, zone, name = parts
        return f"{CONSOLE}/compute/instancesDetail/zones/{zone}/instances/{name}?project={project}&tab=permissions"
    if resource.connector == "pubsub":
        return f"{CONSOLE}/cloudpubsub/topic/detail/{parts[3]}?project={parts[1]}"
    return ""


def managers_of(person_id: str, people: Mapping[str, DirectoryEntry]) -> list[str]:
    chain: list[str] = []
    current = people.get(person_id)
    while current and current.manager_id and current.manager_id not in chain:
        chain.append(current.manager_id)
        current = people.get(current.manager_id)
    return chain


def manages(actor: UserContext, person_id: str, people: Mapping[str, DirectoryEntry]) -> bool:
    return actor.user_id in managers_of(person_id, people)


def may_act_for(actor: UserContext, person_id: str, people: Mapping[str, DirectoryEntry]) -> bool:
    return bool(ADMINS.intersection(actor.groups)) or manages(actor, person_id, people)


def owns(actor: UserContext, resource: Resource | None) -> bool:
    if resource is None:
        return False
    return actor.user_id == resource.owner_id or (
        resource.owner_group not in ("", MANAGERS) and resource.owner_group in actor.groups
    )


def _directory(entries: list[DirectoryEntry]) -> dict[str, DirectoryEntry]:
    return {entry.user_id: entry for entry in entries}


def _decorate(grant: Row, resources: Mapping[str, Resource], people: Mapping[str, DirectoryEntry]) -> Row:
    resource = resources.get(grant["system"])
    holder = people.get(grant["requester_id"])
    return {
        **grant,
        "display_name": holder.display_name if holder else grant["requester_id"],
        "resource_id": resource.resource_id if resource else None,
        "kind": resource.kind if resource else None,
        "risk": resource.risk if resource else None,
        "live_system": bool(grant.get("connector")),
        "console_url": console_url(resource) if resource else "",
    }


async def _context(people: People, resources: Resources) -> tuple[dict[str, DirectoryEntry], dict[str, Resource]]:
    return _directory(await people.all()), {resource.name: resource for resource in await resources.all()}


async def person_access(
    actor: UserContext, person_id: str, people: People, resources: Resources, grants: Grants
) -> dict[str, Any]:
    directory, catalog_by_name = await _context(people, resources)
    entry = directory.get(person_id)
    if entry is None:
        raise AccessNotFoundError("That person is not in the directory")
    may_act = may_act_for(actor, person_id, directory)
    helper = DESK in actor.groups or bool(OVERSEERS.intersection(actor.groups))
    if actor.user_id != person_id and not may_act and not helper:
        raise AccessForbiddenError("You can see your own access and the access of the people you manage")
    manager = directory.get(entry.manager_id or "")
    held = [grant for grant in await grants.live() if grant["requester_id"] == person_id]
    return {
        "person": {
            "user_id": entry.user_id,
            "display_name": entry.display_name,
            "title": entry.title,
            "department": entry.department,
            "manager": manager.display_name if manager else None,
            "cloud_principal": entry.cloud_principal,
        },
        "grants": [_decorate(grant, catalog_by_name, directory) for grant in held],
        "can_change": may_act,
    }


async def resource_access(
    actor: UserContext, resource_id: str, people: People, resources: Resources, grants: Grants
) -> dict[str, Any]:
    directory, catalog_by_name = await _context(people, resources)
    resource = next((item for item in catalog_by_name.values() if item.resource_id == resource_id), None)
    if resource is None:
        raise AccessNotFoundError("That resource is not in the catalog")
    owner = owns(actor, resource) or bool(ADMINS.intersection(actor.groups))
    sees_all = owner or bool(OVERSEERS.intersection(actor.groups))
    if not sees_all and MANAGERS not in actor.groups:
        raise AccessForbiddenError("Only the resource's owners, managers and security leads can see who holds it")
    holders = [
        _decorate(grant, catalog_by_name, directory)
        for grant in await grants.live()
        if grant["system"] == resource.name and (sees_all or manages(actor, grant["requester_id"], directory))
    ]
    return {
        "resource": {**asdict(resource), "aliases": list(resource.aliases), "console_url": console_url(resource)},
        "holders": holders,
        "can_change": owner or (not sees_all and bool(holders)),
    }


async def revocation(
    actor: UserContext, grant_id: str, reason: str, people: People, resources: Resources, grants: Grants
) -> Row:
    grant = await grants.find(grant_id)
    if grant is None:
        raise AccessNotFoundError("That access grant does not exist")
    if not grant["live"]:
        raise AccessError("That access has already ended")
    directory, catalog_by_name = await _context(people, resources)
    resource = catalog_by_name.get(grant["system"])
    holder = grant["requester_id"]
    if actor.user_id != holder and not owns(actor, resource) and not may_act_for(actor, holder, directory):
        raise AccessForbiddenError("You cannot remove this access; ask their manager or a security lead")
    if len(reason.strip()) < MIN_REASON:
        raise AccessError("Say briefly why the access is being removed; the person is told")
    return _decorate(grant, catalog_by_name, directory)


async def verification(actor: UserContext, grant_id: str, people: People, resources: Resources, grants: Grants) -> Row:
    grant = await grants.find(grant_id)
    if grant is None:
        raise AccessNotFoundError("That access grant does not exist")
    directory, catalog_by_name = await _context(people, resources)
    holder = grant["requester_id"]
    sees = actor.user_id == holder or bool(OVERSEERS.intersection(actor.groups))
    if not sees and not owns(actor, catalog_by_name.get(grant["system"])) and not manages(actor, holder, directory):
        raise AccessForbiddenError("Only the person, their managers, the owner or an overseer can check this access")
    return _decorate(grant, catalog_by_name, directory)


async def on_behalf(
    actor: UserContext, person_id: str, resource_id: str, role: str, reason: str, people: People, resources: Resources
) -> AgentRunRequest:
    if actor.user_id == person_id:
        return await catalog.access_request(actor, people, resources, resource_id, role, reason)
    directory = _directory(await people.all())
    entry = directory.get(person_id)
    if entry is None:
        raise AccessNotFoundError("That person is not in the directory")
    if DESK not in actor.groups and not may_act_for(actor, person_id, directory):
        raise AccessForbiddenError(
            "Only the person's manager, the service desk or a security lead can ask on their behalf"
        )
    asker = directory.get(actor.user_id)
    note = f"{reason.strip()} (asked by {asker.display_name if asker else actor.user_id})"
    target = UserContext(entry.user_id, list(entry.groups))
    return await catalog.access_request(target, people, resources, resource_id, role, note)


async def change(
    actor: UserContext, grant_id: str, role: str, reason: str, people: People, resources: Resources, grants: Grants
) -> tuple[AgentRunRequest, Row]:
    old = await revocation(actor, grant_id, reason, people, resources, grants)
    if old["resource_id"] is None:
        raise AccessError("That access is not in the catalog, so it can only be removed")
    if old["role"] == role:
        raise AccessError(f"{old['display_name']} already has {role} access")
    run = await on_behalf(actor, old["requester_id"], old["resource_id"], role, reason, people, resources)
    return run, old


def settlement(actor: UserContext, approval: Mapping[str, Any] | None) -> str:
    if approval is None:
        return "started"
    if approval["status"] in SETTLED:
        return "approved"
    if approval["status"] != "PENDING":
        return str(approval["status"]).lower()
    if approval["requester_id"] != actor.user_id and can_decide(actor, approval):
        return "decide"
    return "pending"
