from datetime import UTC, datetime
from typing import Any

import pytest

from api import accounts
from common.models import UserContext
from common.passwords import hash_password

ADMIN = UserContext("root", ["admins", "employees"])
ALICE = UserContext("alice", ["employees"])
FAST = 1_000
BOOT = {"root": {"groups": ["admins", "employees"], "password": hash_password("bootstrap-secret", iterations=FAST)}}


class Store:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def get(self, username: str) -> dict[str, Any] | None:
        return self.rows.get(username)

    async def all(self) -> list[dict[str, Any]]:
        return [self.rows[name] for name in sorted(self.rows)]

    async def create(self, username: str, password_hash: str, groups: list[str], created_by: str) -> bool:
        if username in self.rows:
            return False
        self.rows[username] = {
            "username": username,
            "password_hash": password_hash,
            "groups": groups,
            "disabled": False,
            "created_by": created_by,
            "created_at": datetime(2026, 11, 27, tzinfo=UTC),
        }
        return True

    async def update(
        self, username: str, groups: list[str] | None, password_hash: str | None, disabled: bool | None
    ) -> None:
        row = self.rows[username]
        row["groups"] = groups if groups is not None else row["groups"]
        row["password_hash"] = password_hash or row["password_hash"]
        row["disabled"] = row["disabled"] if disabled is None else disabled


async def test_an_admin_creates_an_account_with_roles_and_it_can_sign_in() -> None:
    store = Store()
    made = await accounts.create_account(ADMIN, store, " Alice ", "correct horse battery", ["employees"], BOOT)
    assert made == {
        "username": "alice",
        "groups": ["employees"],
        "disabled": False,
        "created_by": "root",
        "created_at": "2026-11-27T00:00:00+00:00",
        "source": "database",
    }
    assert "password" not in str(made)
    signed_in = await accounts.authenticate(store, "ALICE", "correct horse battery", BOOT)
    assert signed_in == UserContext("alice", ["employees"])
    assert await accounts.authenticate(store, "alice", "wrong password!", BOOT) is None


async def test_the_bootstrap_admin_signs_in_from_configuration() -> None:
    assert await accounts.authenticate(Store(), "root", "bootstrap-secret", BOOT) == ADMIN
    assert await accounts.authenticate(Store(), "root", "nope", BOOT) is None
    assert await accounts.authenticate(Store(), "nobody", "bootstrap-secret", BOOT) is None


async def test_only_admins_manage_accounts() -> None:
    with pytest.raises(accounts.AccountForbidden):
        await accounts.list_accounts(ALICE, Store(), BOOT)
    with pytest.raises(accounts.AccountForbidden):
        await accounts.create_account(ALICE, Store(), "eve", "long enough pw", ["admins"], BOOT)
    with pytest.raises(accounts.AccountForbidden):
        await accounts.update_account(ALICE, Store(), "alice", groups=["admins"])


@pytest.mark.parametrize(
    ("username", "password", "groups"),
    [
        ("1abc", "long enough pw", ["employees"]),
        ("a", "long enough pw", ["employees"]),
        ("bob", "short", ["employees"]),
        ("bob", "long enough pw", []),
        ("bob", "long enough pw", ["superusers"]),
    ],
)
async def test_bad_names_passwords_and_roles_are_refused(username: str, password: str, groups: list[str]) -> None:
    with pytest.raises(accounts.AccountError):
        await accounts.create_account(ADMIN, Store(), username, password, groups, BOOT)


async def test_names_are_unique_across_the_database_and_configuration() -> None:
    store = Store()
    await accounts.create_account(ADMIN, store, "bob", "long enough pw", ["contractors"], BOOT)
    with pytest.raises(accounts.AccountConflict):
        await accounts.create_account(ADMIN, store, "bob", "long enough pw", ["contractors"], BOOT)
    with pytest.raises(accounts.AccountConflict):
        await accounts.create_account(ADMIN, store, "root", "long enough pw", ["employees"], BOOT)


async def test_roles_passwords_and_access_can_be_changed_and_a_disabled_account_cannot_sign_in() -> None:
    store = Store()
    await accounts.create_account(ADMIN, store, "carol", "long enough pw", ["employees"], BOOT)
    changed = await accounts.update_account(ADMIN, store, "carol", groups=["managers", "employees"])
    assert changed["groups"] == ["employees", "managers"]
    await accounts.update_account(ADMIN, store, "carol", password="a brand new password")
    assert await accounts.authenticate(store, "carol", "a brand new password", BOOT) is not None
    await accounts.update_account(ADMIN, store, "carol", disabled=True)
    assert await accounts.authenticate(store, "carol", "a brand new password", BOOT) is None
    with pytest.raises(accounts.AccountNotFound):
        await accounts.update_account(ADMIN, store, "root", groups=["employees"])
    with pytest.raises(accounts.AccountError):
        await accounts.update_account(ADMIN, store, "carol", password="short")


async def test_an_admin_cannot_lock_themselves_out() -> None:
    store = Store()
    await accounts.create_account(ADMIN, store, "ops", "long enough pw", ["admins"], BOOT)
    me = UserContext("ops", ["admins"])
    with pytest.raises(accounts.AccountForbidden):
        await accounts.update_account(me, store, "ops", disabled=True)
    with pytest.raises(accounts.AccountForbidden):
        await accounts.update_account(me, store, "ops", groups=["employees"])
    assert (await accounts.update_account(me, store, "ops", groups=["admins", "operators"]))["groups"] == [
        "admins",
        "operators",
    ]


async def test_the_list_shows_configuration_and_database_accounts_without_secrets() -> None:
    store = Store()
    await accounts.create_account(ADMIN, store, "dave", "long enough pw", ["security-leads"], BOOT)
    listed = await accounts.list_accounts(ADMIN, store, BOOT)
    assert [(row["username"], row["source"]) for row in listed] == [("root", "configuration"), ("dave", "database")]
    assert listed[0]["created_at"] is None and "hash" not in str(listed)
