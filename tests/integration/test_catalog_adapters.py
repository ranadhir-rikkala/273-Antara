import pytest

from api.catalog.postgres import PostgresGrants

pytestmark = pytest.mark.integration


async def test_live_grants_are_listed_for_their_owner_and_the_owner_is_known(db) -> None:
    async with db.connection() as conn:
        live, ended = [
            (
                await (
                    await conn.execute(
                        "INSERT INTO access_grants "
                        "(run_id, requester_id, system, role, expires_at, connector, binding) "
                        "VALUES (%s, 'alice', 'Finance ledger (BigQuery)', 'read', now() + make_interval(secs => %s), "
                        "'bigquery', 'READER on finance_ledger') RETURNING grant_id::text",
                        (run, seconds),
                    )
                ).fetchone()
            )[0]
            for run, seconds in (("run-41", 3600), ("run-42", -60))
        ]
    grants = PostgresGrants(db)
    [mine] = await grants.live_for("alice")
    assert (mine["grant_id"], mine["connector"], mine["binding"]) == (live, "bigquery", "READER on finance_ledger")
    assert mine["expires_at"] is not None
    assert (mine["checked_at"], mine["checked_live"]) == (None, None)
    async with db.connection() as conn:
        await conn.execute(
            "UPDATE access_grants SET verified_at = now(), verified_live = true WHERE grant_id::text = %s", (live,)
        )
    [checked] = await grants.live_for("alice")
    assert checked["checked_live"] is True and checked["checked_at"].startswith("20")
    assert await grants.live_for("bob") == []
    assert (await grants.owner_of(ended), await grants.owner_of("missing")) == ("alice", None)
