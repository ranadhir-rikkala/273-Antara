import re
from pathlib import Path

import pytest
from psycopg_pool import AsyncConnectionPool

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def in_place_files() -> list[Path]:
    script = (ROOT / "scripts" / "migrate.sh").read_text()
    listed = re.search(r'IN_PLACE="([^"]+)"', script)
    assert listed
    return [ROOT / name for name in listed.group(1).split()]


async def rerun(db: AsyncConnectionPool) -> None:
    for path in in_place_files():
        async with db.connection() as conn:
            await conn.execute(path.read_text().encode())


async def resource_ids(db: AsyncConnectionPool) -> set[str]:
    async with db.connection() as conn:
        rows = await (await conn.execute("SELECT resource_id FROM resources")).fetchall()
    return {row[0] for row in rows}


async def test_in_place_migrations_run_twice_without_error(db: AsyncConnectionPool) -> None:
    await rerun(db)
    await rerun(db)


async def test_rerunning_migrations_never_makes_antaras_own_namespace_grantable(db: AsyncConnectionPool) -> None:
    await rerun(db)
    await rerun(db)
    ids = await resource_ids(db)
    assert "gke-antara" not in ids
    assert "k8s-northwind-apps" in ids


async def test_rerunning_migrations_clears_alerts_raised_by_finished_job_pods(db: AsyncConnectionPool) -> None:
    async with db.connection() as conn:
        for fingerprint, pod in (("fp-job", "signoz-telemetrystore-migrator-tm7hf"), ("fp-api", "api-7d9f")):
            await conn.execute(
                "INSERT INTO alerts (fingerprint, name, severity, summary, system, labels, starts_at) "
                "VALUES (%s, 'Containers not ready', 'error', 'has not been ready', 'kubernetes', "
                "jsonb_build_object('k8s.pod.name', %s::text), now())",
                (fingerprint, pod),
            )
    await rerun(db)
    await rerun(db)
    async with db.connection() as conn:
        rows = dict(await (await conn.execute("SELECT fingerprint, status FROM alerts")).fetchall())
        events = await (await conn.execute("SELECT kind, actor FROM alert_events")).fetchall()
    assert rows == {"fp-job": "resolved", "fp-api": "firing"}
    assert events == [("resolved", "antara")]
