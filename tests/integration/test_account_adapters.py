import pytest

from api.postgres import PostgresAccountStore

pytestmark = pytest.mark.integration


async def test_accounts_are_created_once_read_listed_and_updated(db) -> None:
    async with db.connection() as conn:
        await conn.execute("TRUNCATE accounts")
    store = PostgresAccountStore(db)
    assert await store.get("alice") is None
    assert await store.create("alice", "hash-1", ["employees"], "root") is True
    assert await store.create("alice", "hash-2", ["admins"], "root") is False
    await store.create("bob", "hash-3", ["contractors"], "root")
    assert [row["username"] for row in await store.all()] == ["alice", "bob"]
    await store.update("alice", ["employees", "managers"], None, None)
    alice = await store.get("alice")
    assert (alice["groups"], alice["password_hash"], alice["disabled"]) == (["employees", "managers"], "hash-1", False)
    await store.update("alice", None, "hash-9", True)
    alice = await store.get("alice")
    assert (alice["groups"], alice["password_hash"], alice["disabled"]) == (["employees", "managers"], "hash-9", True)
    assert alice["created_by"] == "root" and alice["created_at"].tzinfo is not None
