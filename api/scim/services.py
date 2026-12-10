import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from api.directory.services import KNOWN_GROUPS
from api.lifecycle.services import lifecycle_kind, principal_for
from api.scim.ports import AuditLog, DirectoryStore, GroupStore, Lifecycle
from common.models import DirectoryAccount, DirectoryEntry, ScimGroup

USER = "urn:ietf:params:scim:schemas:core:2.0:User"
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
CONFIG = "urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"
RESOURCE_TYPE = "urn:ietf:params:scim:schemas:core:2.0:ResourceType"
SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Schema"
ACTOR = "scim"
SOURCE = "scim"
MAX_PAGE = 200
EMPLOYEES, CONTRACTORS = "employees", "contractors"
CONTRACTOR_TYPES = frozenset({"contractor", "contractors", "guest", "vendor"})
FILTER = re.compile(r'^\s*([A-Za-z.:]+)\s+eq\s+"((?:[^"\\]|\\.)*)"\s*$', re.IGNORECASE)
MEMBER_PATH = re.compile(r'^members\[value eq "([^"]+)"\]$', re.IGNORECASE)
USER_FILTERS = {"username": "userName", "externalid": "externalId", "id": "id"}
GROUP_FILTERS = {"displayname": "displayName", "externalid": "externalId", "id": "id"}
PATHS = {
    "username": "userName",
    "externalid": "externalId",
    "displayname": "displayName",
    "name.formatted": "displayName",
    "name.givenname": "givenName",
    "name.familyname": "familyName",
    "title": "title",
    "active": "active",
    "usertype": "userType",
    "department": "department",
    "manager": "manager",
    "manager.value": "manager",
}
TRUE = frozenset({"true", "1", "yes"})


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.scim_type = scim_type


def error_body(error: ScimError) -> dict[str, Any]:
    body = {"schemas": [ERROR], "status": str(error.status), "detail": error.detail}
    return {**body, "scimType": error.scim_type} if error.scim_type else body


def _bool(value: Any) -> bool:
    return value if isinstance(value, bool) else str(value).strip().lower() in TRUE


def _value(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("value")
    return "" if value is None else str(value).strip()


def _email(value: Any) -> str:
    if isinstance(value, list):
        primary = next((item for item in value if isinstance(item, Mapping) and item.get("primary")), None)
        value = primary or (value[0] if value else "")
    return _value(value)


def parse_filter(text: str | None, allowed: Mapping[str, str]) -> tuple[str, str] | None:
    if not text:
        return None
    match = FILTER.match(text)
    if not match or match.group(1).lower() not in allowed:
        raise ScimError(400, f"Only eq filters on {', '.join(allowed.values())} are supported", "invalidFilter")
    return allowed[match.group(1).lower()], match.group(2).replace('\\"', '"')


def _key(path: str) -> str | None:
    lowered = path.strip().lower()
    if lowered.startswith(ENTERPRISE.lower() + ":"):
        lowered = lowered[len(ENTERPRISE) + 1 :]
    if lowered.startswith("emails"):
        return "email"
    return PATHS.get(lowered)


def attributes(body: Mapping[str, Any]) -> dict[str, Any]:
    name = body.get("name") or {}
    extension = body.get(ENTERPRISE) or {}
    given, family = str(name.get("givenName") or ""), str(name.get("familyName") or "")
    return {
        "userName": str(body.get("userName") or "").strip(),
        "externalId": str(body.get("externalId") or "").strip(),
        "displayName": str(body.get("displayName") or name.get("formatted") or f"{given} {family}").strip(),
        "givenName": given,
        "familyName": family,
        "title": str(body.get("title") or ""),
        "active": _bool(body.get("active", True)),
        "userType": str(body.get("userType") or ""),
        "email": _email(body.get("emails") or []),
        "department": str(extension.get("department") or ""),
        "manager": _value(extension.get("manager")),
    }


def _assign(attrs: dict[str, Any], key: str | None, value: Any) -> None:
    if key is None:
        return
    if key == "active":
        attrs[key] = _bool(value)
    elif key == "email":
        attrs[key] = _email(value)
    elif key == "manager":
        attrs[key] = _value(value)
    else:
        attrs[key] = "" if value is None else str(value)


def _assign_all(attrs: dict[str, Any], values: Mapping[str, Any]) -> None:
    for name, value in values.items():
        if name == "name" and isinstance(value, Mapping):
            _assign_all(attrs, {f"name.{part}": inner for part, inner in value.items()})
        elif name == ENTERPRISE and isinstance(value, Mapping):
            _assign_all(attrs, value)
        else:
            _assign(attrs, _key(name), value)


def _operations(body: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    operations = body.get("Operations")
    if not isinstance(operations, list) or not operations:
        raise ScimError(400, "A PATCH needs a list of Operations", "invalidSyntax")
    return operations


def patch_user(attrs: dict[str, Any], body: Mapping[str, Any]) -> dict[str, Any]:
    changed = dict(attrs)
    for operation in _operations(body):
        op, path, value = str(operation.get("op", "")).lower(), operation.get("path"), operation.get("value")
        if op not in ("add", "replace", "remove"):
            raise ScimError(400, f"Unknown PATCH op {operation.get('op')}", "invalidSyntax")
        if op == "remove":
            key = _key(str(path or ""))
            if key and key != "active":
                changed[key] = ""
        elif path:
            _assign(changed, _key(str(path)), value)
        elif isinstance(value, Mapping):
            _assign_all(changed, value)
        else:
            raise ScimError(400, "A PATCH without a path needs an object value", "invalidValue")
    return changed


def flatten(account: DirectoryAccount) -> dict[str, Any]:
    entry = account.entry
    return {
        "userName": account.user_name or entry.user_id,
        "externalId": account.external_id,
        "displayName": entry.display_name,
        "givenName": account.given_name,
        "familyName": account.family_name,
        "title": entry.title,
        "active": entry.active,
        "userType": CONTRACTORS if CONTRACTORS in entry.groups else "",
        "email": account.email,
        "department": entry.department,
        "manager": entry.manager_id or "",
    }


def user_id_for(user_name: str) -> str:
    local = re.sub(r"[^a-z0-9._-]", "", user_name.split("@")[0].lower())[:30]
    return local if re.match(r"^[a-z]", local) and len(local) > 1 else f"u-{local}"[:30]


async def _free_id(user_name: str, store: DirectoryStore) -> str:
    base = user_id_for(user_name)
    candidate, suffix = base, 2
    while await store.taken(candidate):
        candidate, suffix = f"{base}{suffix}", suffix + 1
    return candidate


def _groups(attrs: Mapping[str, Any], current: Sequence[str] | None) -> list[str]:
    if current is not None:
        return sorted(current)
    return [CONTRACTORS if attrs["userType"].lower() in CONTRACTOR_TYPES else EMPLOYEES]


def build_account(
    attrs: Mapping[str, Any], user_id: str, existing: DirectoryAccount | None, principal_template: str
) -> DirectoryAccount:
    if not attrs["userName"]:
        raise ScimError(400, "userName is required", "invalidValue")
    display = attrs["displayName"] or f"{attrs['givenName']} {attrs['familyName']}".strip() or attrs["userName"]
    old = existing.entry if existing else None
    manager = attrs["manager"] if attrs["manager"] and attrs["manager"] != user_id else None
    principal = old.cloud_principal if old and old.cloud_principal else principal_for(user_id, principal_template)
    entry = DirectoryEntry(
        user_id,
        display[:80],
        attrs["title"][:80],
        attrs["department"][:60],
        manager,
        _groups(attrs, old.groups if old else None),
        old.source if old else SOURCE,
        attrs["active"],
        principal or attrs["email"],
    )
    return DirectoryAccount(
        entry,
        attrs["userName"],
        attrs["externalId"],
        attrs["email"],
        attrs["givenName"],
        attrs["familyName"],
        existing.created_at if existing else None,
        existing.updated_at if existing else None,
    )


def _meta(kind: str, base: str, resource_id: str, created: str | None, updated: str | None) -> dict[str, Any]:
    plural = "Users" if kind == "User" else "Groups"
    meta = {"resourceType": kind, "location": f"{base}/{plural}/{resource_id}"}
    return {**meta, **({"created": created} if created else {}), **({"lastModified": updated} if updated else {})}


def render_user(account: DirectoryAccount, groups: Sequence[ScimGroup], base: str) -> dict[str, Any]:
    entry = account.entry
    user: dict[str, Any] = {
        "schemas": [USER, ENTERPRISE],
        "id": entry.user_id,
        "userName": account.user_name or entry.user_id,
        "displayName": entry.display_name,
        "name": {"formatted": entry.display_name, "givenName": account.given_name, "familyName": account.family_name},
        "title": entry.title,
        "active": entry.active,
        "emails": [{"value": account.email, "type": "work", "primary": True}] if account.email else [],
        "groups": [{"value": group.group_id, "display": group.display_name} for group in groups],
        ENTERPRISE: {
            "department": entry.department,
            **({"manager": {"value": entry.manager_id}} if entry.manager_id else {}),
        },
        "meta": _meta("User", base, entry.user_id, account.created_at, account.updated_at),
    }
    return {**user, "externalId": account.external_id} if account.external_id else user


def list_response(resources: list[dict[str, Any]], total: int, start: int) -> dict[str, Any]:
    return {
        "schemas": [LIST],
        "totalResults": total,
        "startIndex": start,
        "itemsPerPage": len(resources),
        "Resources": resources,
    }


def _window(start: int | None, count: int | None) -> tuple[int, int]:
    return max(1, start or 1), min(MAX_PAGE, max(0, MAX_PAGE if count is None else count))


async def _account(store: DirectoryStore, user_id: str) -> DirectoryAccount:
    account = await store.get(user_id)
    if account is None:
        raise ScimError(404, f"User {user_id} not found")
    return account


async def get_user(user_id: str, store: DirectoryStore, groups: GroupStore, base: str) -> dict[str, Any]:
    account = await _account(store, user_id)
    return render_user(account, await groups.of(user_id), base)


async def list_users(
    query: str | None, start: int | None, count: int | None, store: DirectoryStore, groups: GroupStore, base: str
) -> dict[str, Any]:
    first, size = _window(start, count)
    wanted = parse_filter(query, USER_FILTERS)
    if wanted is None:
        total, accounts = await store.page(first, size)
    else:
        attribute, value = wanted
        found = await store.get(value) if attribute == "id" else await store.find(attribute, value)
        accounts = [found] if found else []
        total = len(accounts)
    rendered = [render_user(account, await groups.of(account.entry.user_id), base) for account in accounts]
    return list_response(rendered, total, first)


async def _apply(
    before: DirectoryAccount | None,
    after: DirectoryAccount,
    store: DirectoryStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
) -> None:
    if before is None:
        await store.create(after)
    else:
        await store.save(after)
    action = "scim.user-created" if before is None else "scim.user-updated"
    await audit.record(ACTOR, action, {"user_id": after.entry.user_id, "user_name": after.user_name})
    kind = lifecycle_kind(before.entry if before else None, after.entry)
    if kind:
        await lifecycle.begin(kind, before.entry if before else None, after.entry, ACTOR, SOURCE)


async def _unique(attrs: Mapping[str, Any], user_id: str | None, store: DirectoryStore) -> None:
    for attribute in ("userName", "externalId"):
        if attrs[attribute]:
            other = await store.find(attribute, attrs[attribute])
            if other and other.entry.user_id != user_id:
                raise ScimError(409, f"{attribute} {attrs[attribute]} is already used", "uniqueness")


async def create_user(
    body: Mapping[str, Any],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    principal_template: str,
    base: str,
) -> dict[str, Any]:
    attrs = attributes(body)
    await _unique(attrs, None, store)
    user_id = await _free_id(attrs["userName"] or "user", store)
    account = build_account(attrs, user_id, None, principal_template)
    await _apply(None, account, store, lifecycle, audit)
    return await get_user(user_id, store, groups, base)


async def _change(
    user_id: str,
    attrs: dict[str, Any],
    before: DirectoryAccount,
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    principal_template: str,
    base: str,
) -> dict[str, Any]:
    await _unique(attrs, user_id, store)
    after = build_account(attrs, user_id, before, principal_template)
    await _apply(before, after, store, lifecycle, audit)
    return await get_user(user_id, store, groups, base)


async def replace_user(
    user_id: str,
    body: Mapping[str, Any],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    principal_template: str,
    base: str,
) -> dict[str, Any]:
    before = await _account(store, user_id)
    return await _change(user_id, attributes(body), before, store, groups, lifecycle, audit, principal_template, base)


async def update_user(
    user_id: str,
    body: Mapping[str, Any],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    principal_template: str,
    base: str,
) -> dict[str, Any]:
    before = await _account(store, user_id)
    attrs = patch_user(flatten(before), body)
    return await _change(user_id, attrs, before, store, groups, lifecycle, audit, principal_template, base)


async def delete_user(user_id: str, store: DirectoryStore, lifecycle: Lifecycle, audit: AuditLog) -> None:
    before = await _account(store, user_id)
    await store.delete(user_id)
    await audit.record(ACTOR, "scim.user-deleted", {"user_id": user_id})
    if before.entry.active:
        await lifecycle.begin("leaver", before.entry, replace(before.entry, active=False), ACTOR, SOURCE)


def role_for(display_name: str, mapping: Mapping[str, str]) -> str:
    role = mapping.get(display_name) or display_name
    return role if role in KNOWN_GROUPS else ""


async def _members(group: ScimGroup, store: DirectoryStore, groups: GroupStore) -> list[str]:
    if group.role:
        return sorted(account.entry.user_id for account in await store.with_role(group.role))
    return sorted(await groups.members(group.group_id))


async def render_group(group: ScimGroup, store: DirectoryStore, groups: GroupStore, base: str) -> dict[str, Any]:
    rendered: dict[str, Any] = {
        "schemas": [GROUP],
        "id": group.group_id,
        "displayName": group.display_name,
        "members": [
            {"value": user_id, "$ref": f"{base}/Users/{user_id}"} for user_id in await _members(group, store, groups)
        ],
        "meta": _meta("Group", base, group.group_id, group.created_at, group.updated_at),
    }
    return {**rendered, "externalId": group.external_id} if group.external_id else rendered


async def _group(groups: GroupStore, group_id: str) -> ScimGroup:
    group = await groups.get(group_id)
    if group is None:
        raise ScimError(404, f"Group {group_id} not found")
    return group


async def get_group(group_id: str, store: DirectoryStore, groups: GroupStore, base: str) -> dict[str, Any]:
    return await render_group(await _group(groups, group_id), store, groups, base)


async def list_groups(
    query: str | None,
    start: int | None,
    count: int | None,
    store: DirectoryStore,
    groups: GroupStore,
    base: str,
    with_members: bool = True,
) -> dict[str, Any]:
    first, size = _window(start, count)
    wanted = parse_filter(query, GROUP_FILTERS)
    if wanted is None:
        total, found = await groups.page(first, size)
    else:
        attribute, value = wanted
        one = await groups.get(value) if attribute == "id" else await groups.find(attribute, value)
        found = [one] if one else []
        total = len(found)
    rendered = [await render_group(group, store, groups, base) for group in found]
    if not with_members:
        rendered = [{key: value for key, value in group.items() if key != "members"} for group in rendered]
    return list_response(rendered, total, first)


def _member_ids(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value] if value else []
    return [_value(item) for item in items if _value(item)]


async def _set_members(
    group: ScimGroup,
    wanted: Sequence[str],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
) -> None:
    current = set(await _members(group, store, groups))
    known = [user_id for user_id in dict.fromkeys(wanted) if await store.get(user_id)]
    if not group.role:
        await groups.set_members(group.group_id, known)
        return
    for user_id in sorted(set(known) ^ current):
        before = await _account(store, user_id)
        held = set(before.entry.groups)
        roles = held | {group.role} if user_id in known else held - {group.role}
        after = replace(before, entry=replace(before.entry, groups=sorted(roles)))
        await _apply(before, after, store, lifecycle, audit)


async def create_group(
    body: Mapping[str, Any],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    mapping: Mapping[str, str],
    group_id: str,
    base: str,
) -> dict[str, Any]:
    name = str(body.get("displayName") or "").strip()
    if not name:
        raise ScimError(400, "displayName is required", "invalidValue")
    if await groups.find("displayName", name):
        raise ScimError(409, f"Group {name} already exists", "uniqueness")
    group = ScimGroup(group_id, name, str(body.get("externalId") or ""), role_for(name, mapping))
    await groups.create(group)
    await audit.record(ACTOR, "scim.group-created", {"group_id": group_id, "role": group.role})
    await _set_members(group, _member_ids(body.get("members")), store, groups, lifecycle, audit)
    return await get_group(group_id, store, groups, base)


async def replace_group(
    group_id: str,
    body: Mapping[str, Any],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    base: str,
) -> dict[str, Any]:
    group = await _group(groups, group_id)
    renamed = replace(
        group,
        display_name=str(body.get("displayName") or group.display_name),
        external_id=str(body.get("externalId") or group.external_id),
    )
    await groups.save(renamed)
    await _set_members(renamed, _member_ids(body.get("members")), store, groups, lifecycle, audit)
    return await get_group(group_id, store, groups, base)


async def update_group(
    group_id: str,
    body: Mapping[str, Any],
    store: DirectoryStore,
    groups: GroupStore,
    lifecycle: Lifecycle,
    audit: AuditLog,
    base: str,
) -> dict[str, Any]:
    group = await _group(groups, group_id)
    members = list(await _members(group, store, groups))
    renamed = group
    for operation in _operations(body):
        op, path, value = str(operation.get("op", "")).lower(), str(operation.get("path") or ""), operation.get("value")
        targeted = MEMBER_PATH.match(path)
        if op == "remove" and targeted:
            members = [user_id for user_id in members if user_id != targeted.group(1)]
        elif path.lower() == "members" and op == "remove":
            dropped = set(_member_ids(value))
            members = [user_id for user_id in members if user_id not in dropped] if dropped else []
        elif path.lower() == "members" and op == "add":
            members += [user_id for user_id in _member_ids(value) if user_id not in members]
        elif path.lower() == "members" and op == "replace":
            members = _member_ids(value)
        elif op in ("add", "replace") and path.lower() in ("displayname", "externalid"):
            field = "display_name" if path.lower() == "displayname" else "external_id"
            renamed = replace(renamed, **{field: str(value or "")})
        elif op in ("add", "replace") and not path and isinstance(value, Mapping):
            renamed = replace(
                renamed,
                display_name=str(value.get("displayName") or renamed.display_name),
                external_id=str(value.get("externalId") or renamed.external_id),
            )
            if "members" in value:
                members += [user_id for user_id in _member_ids(value["members"]) if user_id not in members]
        else:
            raise ScimError(400, f"Unsupported PATCH {op} on {path or 'the group'}", "invalidPath")
    if renamed != group:
        await groups.save(renamed)
    await _set_members(renamed, members, store, groups, lifecycle, audit)
    return await get_group(group_id, store, groups, base)


async def delete_group(group_id: str, groups: GroupStore, audit: AuditLog) -> None:
    group = await _group(groups, group_id)
    if group.role:
        await groups.save(replace(group, external_id=""))
    else:
        await groups.delete(group_id)
    await audit.record(ACTOR, "scim.group-deleted", {"group_id": group_id, "role": group.role})


def service_provider_config(base: str) -> dict[str, Any]:
    return {
        "schemas": [CONFIG],
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_PAGE},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "Bearer token",
                "description": "The SCIM_TOKEN secret, sent as Authorization: Bearer <token>",
                "primary": True,
            }
        ],
        "meta": {"resourceType": "ServiceProviderConfig", "location": f"{base}/ServiceProviderConfig"},
    }


def resource_types(base: str) -> dict[str, Any]:
    types = [
        {
            "schemas": [RESOURCE_TYPE],
            "id": "User",
            "name": "User",
            "endpoint": "/Users",
            "schema": USER,
            "schemaExtensions": [{"schema": ENTERPRISE, "required": False}],
            "meta": {"resourceType": "ResourceType", "location": f"{base}/ResourceTypes/User"},
        },
        {
            "schemas": [RESOURCE_TYPE],
            "id": "Group",
            "name": "Group",
            "endpoint": "/Groups",
            "schema": GROUP,
            "meta": {"resourceType": "ResourceType", "location": f"{base}/ResourceTypes/Group"},
        },
    ]
    return list_response(types, len(types), 1)


def _attribute(name: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "type": kind,
        "multiValued": False,
        "required": False,
        "mutability": "readWrite",
        "returned": "default",
        **extra,
    }


SCHEMAS = (
    (
        USER,
        "User",
        [
            _attribute("userName", required=True, uniqueness="server"),
            _attribute("externalId"),
            _attribute("displayName"),
            _attribute(
                "name",
                "complex",
                subAttributes=[_attribute("givenName"), _attribute("familyName"), _attribute("formatted")],
            ),
            _attribute("title"),
            _attribute("userType"),
            _attribute("active", "boolean"),
            _attribute("emails", "complex", multiValued=True, subAttributes=[_attribute("value"), _attribute("type")]),
            _attribute("groups", "complex", multiValued=True, mutability="readOnly"),
        ],
    ),
    (
        ENTERPRISE,
        "EnterpriseUser",
        [_attribute("department"), _attribute("manager", "complex", subAttributes=[_attribute("value")])],
    ),
    (
        GROUP,
        "Group",
        [
            _attribute("displayName", required=True),
            _attribute("externalId"),
            _attribute("members", "complex", multiValued=True, subAttributes=[_attribute("value")]),
        ],
    ),
)


def schemas(base: str) -> dict[str, Any]:
    items = [
        {
            "schemas": [SCHEMA],
            "id": schema_id,
            "name": name,
            "attributes": attributes_,
            "meta": {"resourceType": "Schema", "location": f"{base}/Schemas/{schema_id}"},
        }
        for schema_id, name, attributes_ in SCHEMAS
    ]
    return list_response(items, len(items), 1)
