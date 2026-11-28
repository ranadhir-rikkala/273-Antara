"""Accounts and roles: who may sign in and which groups they carry. Admins manage them."""

import re
from collections.abc import Mapping
from typing import Any

from api.ports import AccountStore
from common.models import UserContext
from common.passwords import hash_password, verify_password

ROLES = {
    "employees": "User",
    "contractors": "Contractor",
    "managers": "Manager",
    "security-leads": "Security lead",
    "service-desk": "Service desk",
    "operators": "SRE",
    "admins": "Admin",
}
ADMIN_GROUP = "admins"
USERNAME = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")
MIN_PASSWORD = 10


class AccountError(Exception):
    status = 422


class AccountForbidden(AccountError):
    status = 403


class AccountNotFound(AccountError):
    status = 404


class AccountConflict(AccountError):
    status = 409


def _require_admin(user: UserContext) -> None:
    if ADMIN_GROUP not in user.groups:
        raise AccountForbidden("Only admins can manage accounts")


def clean_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME.match(name):
        raise AccountError("Use 2-32 lowercase letters, digits, dots, dashes or underscores, starting with a letter")
    return name


def clean_groups(groups: list[str]) -> list[str]:
    chosen = sorted({group.strip() for group in groups if group.strip()})
    unknown = [group for group in chosen if group not in ROLES]
    if unknown:
        raise AccountError(f"Unknown role: {', '.join(unknown)}")
    if not chosen:
        raise AccountError("Give the account at least one role")
    return chosen


def check_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD} characters")
    return password


def _public(account: Mapping[str, Any], source: str) -> dict[str, Any]:
    created = account.get("created_at")
    return {
        "username": account["username"],
        "groups": list(account["groups"]),
        "disabled": bool(account.get("disabled", False)),
        "created_by": account.get("created_by", "configuration"),
        "created_at": created.isoformat() if created else None,
        "source": source,
    }


async def authenticate(
    store: AccountStore, username: str, password: str, bootstrap: Mapping[str, Mapping[str, Any]]
) -> UserContext | None:
    name = username.strip().lower()
    account = await store.get(name)
    if account is not None:
        if account["disabled"] or not verify_password(password, account["password_hash"]):
            return None
        return UserContext(user_id=name, groups=list(account["groups"]))
    seeded = bootstrap.get(name)
    if seeded and verify_password(password, str(seeded.get("password", ""))):
        return UserContext(user_id=name, groups=list(seeded.get("groups", [])))
    return None


async def list_accounts(
    user: UserContext, store: AccountStore, bootstrap: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    _require_admin(user)
    stored = [_public(account, "database") for account in await store.all()]
    seeded = [
        _public({"username": name, "groups": seed.get("groups", [])}, "configuration")
        for name, seed in sorted(bootstrap.items())
        if name not in {account["username"] for account in stored}
    ]
    return seeded + stored


async def create_account(
    user: UserContext,
    store: AccountStore,
    username: str,
    password: str,
    groups: list[str],
    bootstrap: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    _require_admin(user)
    name, roles = clean_username(username), clean_groups(groups)
    secret = hash_password(check_password(password))
    if name in bootstrap or not await store.create(name, secret, roles, user.user_id):
        raise AccountConflict(f"An account named {name} already exists")
    return _public(await store.get(name) or {}, "database")


async def update_account(
    user: UserContext,
    store: AccountStore,
    username: str,
    groups: list[str] | None = None,
    password: str | None = None,
    disabled: bool | None = None,
) -> dict[str, Any]:
    _require_admin(user)
    name = username.strip().lower()
    if await store.get(name) is None:
        raise AccountNotFound("No such account (accounts from configuration are changed there)")
    roles = clean_groups(groups) if groups is not None else None
    if name == user.user_id and (disabled or (roles is not None and ADMIN_GROUP not in roles)):
        raise AccountForbidden("You cannot disable your own account or remove your own admin role")
    secret = hash_password(check_password(password)) if password else None
    await store.update(name, roles, secret, disabled)
    return _public(await store.get(name) or {}, "database")
