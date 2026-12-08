import pytest

from api.access.postgres import PostgresAccessGrants

pytestmark = pytest.mark.integration


async def test_every_live_grant_is_listed_and_any_grant_can_be_found_with_its_state(db) -> None:
    async with db.connection() as conn:
        live, expired, revoked = [
            (
                await (
                    await conn.execute(
                        "INSERT INTO access_grants (run_id, requester_id, system, role, expires_at, revoked_at, "
                        "connector, binding, principal) VALUES (%s, %s, 'Finance reports bucket', 'read', "
                        "now() + make_interval(secs => %s), CASE WHEN %s THEN now() END, 'gcs', "
                        "'roles/storage.objectViewer on fin', 'persona-x@demo.iam.gserviceaccount.com') "
                        "RETURNING grant_id::text",
                        (run, who, seconds, gone),
                    )
                ).fetchone()
            )[0]
            for run, who, seconds, gone in (
                ("run-51", "alice", 3600, False),
                ("run-52", "leo", -60, False),
                ("run-53", "frank", 3600, True),
            )
        ]
    grants = PostgresAccessGrants(db)
    [only] = await grants.live()
    assert (only["grant_id"], only["requester_id"], only["system"], only["role"]) == (
        live,
        "alice",
        "Finance reports bucket",
        "read",
    )
    assert (only["connector"], only["principal"]) == ("gcs", "persona-x@demo.iam.gserviceaccount.com")
    assert only["granted_at"] and only["expires_at"]
    found = await grants.find(live)
    assert (found["live"], found["revoked_at"], found["binding"]) == (True, None, "roles/storage.objectViewer on fin")
    assert (await grants.find(expired))["live"] is False
    gone = await grants.find(revoked)
    assert (gone["live"], gone["revoked_at"] is not None) == (False, True)
    assert await grants.find("00000000-0000-0000-0000-000000000000") is None
