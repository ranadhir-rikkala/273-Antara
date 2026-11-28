import pytest

from api.postgres import PostgresApprovalInbox, PostgresDocumentCatalog
from common.db import vector_literal
from ingest.postgres import (
    PostgresChunkStore,
    PostgresDocumentLifecycle,
    PostgresPublishUnitOfWork,
    PostgresSearchIndex,
    PostgresVersionStore,
)
from reconciler.adapters import PostgresVersionScanner
from tests.integration.conftest import vector

pytestmark = pytest.mark.integration

PUBLIC = ("00000000-0000-0000-0000-000000000010", "00000000-0000-0000-0000-0000000000b0")
SECRET = ("00000000-0000-0000-0000-000000000020", "00000000-0000-0000-0000-0000000000c0")


async def ingest(db, document: tuple[str, str], groups: list[str], hot: int) -> list[str]:
    document_id, version_id = document
    await PostgresDocumentCatalog(db).create_upload(
        document_id, version_id, "alice", f"{document_id}.md", f"originals/{document_id}", "text/plain", groups
    )
    chunks = PostgresChunkStore(db)
    ids = await chunks.replace_chunks(document_id, version_id, [(1, "first"), (2, "second")])
    await chunks.save_embeddings([(chunk_id, vector(hot)) for chunk_id in ids])
    async with PostgresPublishUnitOfWork(db).begin() as workspace:
        assert await workspace.embedding_counts(version_id) == (2, 2)
        await workspace.activate(document_id, version_id)
    return ids


async def test_chunks_are_replaced_per_version_and_texts_come_back_in_order(db) -> None:
    await PostgresDocumentCatalog(db).create_upload(
        *PUBLIC, "alice", "a.md", "originals/a", "text/plain", ["employees"]
    )
    chunks = PostgresChunkStore(db)
    await chunks.replace_chunks(*PUBLIC, [(1, "old")])
    ids = await chunks.replace_chunks(*PUBLIC, [(1, "new one"), (1, "new two")])
    assert await chunks.texts(ids) == [(ids[0], "new one"), (ids[1], "new two")]
    async with PostgresPublishUnitOfWork(db).begin() as workspace:
        assert await workspace.embedding_counts(PUBLIC[1]) == (2, 0)


async def test_search_respects_document_permissions_and_ranks_by_similarity(db) -> None:
    await ingest(db, PUBLIC, ["employees", "contractors"], hot=1)
    await ingest(db, SECRET, ["employees"], hot=2)
    index = PostgresSearchIndex(db)
    contractor = await index.nearest(vector(2), ["contractors"], 5)
    employee = await index.nearest(vector(2), ["employees"], 5)
    assert {chunk.document_id for chunk in contractor} == {PUBLIC[0]}
    assert employee[0].document_id == SECRET[0] and employee[0].score == pytest.approx(1.0)


async def test_deletion_removes_chunks_and_hides_the_document(db) -> None:
    await ingest(db, PUBLIC, ["employees"], hot=1)
    lifecycle = PostgresDocumentLifecycle(db)
    await lifecycle.start_deletion(PUBLIC[0])
    await lifecycle.finish_deletion(PUBLIC[0], 2)
    assert await PostgresSearchIndex(db).nearest(vector(1), ["employees"], 5) == []
    document = await PostgresDocumentCatalog(db).get(PUBLIC[0])
    assert document["deleted"] is True and document["versions"][0]["status"] == "DELETED"
    assert await PostgresDocumentCatalog(db).list_for_groups(["employees"]) == []


async def test_catalog_lists_by_group_and_reports_missing_documents(db) -> None:
    await ingest(db, PUBLIC, ["contractors"], hot=1)
    listed = await PostgresDocumentCatalog(db).list_for_groups(["contractors"])
    assert [(doc["document_id"], doc["owner_id"]) for doc in listed] == [(PUBLIC[0], "alice")]
    assert await PostgresDocumentCatalog(db).list_for_groups(["employees"]) == []
    assert await PostgresDocumentCatalog(db).get("missing") is None
    titled = await PostgresDocumentCatalog(db).list_for_groups(["contractors"], title=f"{PUBLIC[0]}.md")
    assert [doc["document_id"] for doc in titled] == [PUBLIC[0]]
    assert await PostgresDocumentCatalog(db).list_for_groups(["contractors"], title="other.md") == []


async def test_catalog_details_carry_the_owner_and_who_may_read(db) -> None:
    await PostgresDocumentCatalog(db).create_upload(
        *PUBLIC, "alice", "a.md", "originals/a", "text/plain", ["employees", "managers"]
    )
    document = await PostgresDocumentCatalog(db).get(PUBLIC[0])
    assert document["owner_id"] == "alice"
    assert sorted(document["groups"]) == ["employees", "managers"]


async def test_version_status_and_reconciler_scan(db) -> None:
    await PostgresDocumentCatalog(db).create_upload(
        *PUBLIC, "alice", "a.md", "originals/a", "text/plain", ["employees"]
    )
    versions = PostgresVersionStore(db)
    await versions.set_status(PUBLIC[1], "PROCESSING")
    await versions.set_text_key(PUBLIC[1], "text/a.txt")
    assert await PostgresDocumentCatalog(db).count_in_flight() == 1
    stale = await PostgresVersionScanner(db).stale_versions(["PROCESSING"], 0)
    assert [request.version_id for request in stale] == [PUBLIC[1]]
    assert await PostgresVersionScanner(db).stale_versions(["PROCESSING"], 60) == []
    await versions.set_status(PUBLIC[1], "FAILED", "429 Too Many Requests")
    failed = await PostgresVersionScanner(db).failed_versions(0)
    assert [(request.version_id, error) for request, error in failed] == [(PUBLIC[1], "429 Too Many Requests")]
    assert await PostgresVersionScanner(db).failed_versions(60) == []


async def test_approval_inbox_lists_and_records_decisions(db) -> None:
    async with db.connection() as conn:
        approval_id = (
            await (
                await conn.execute(
                    "INSERT INTO approvals (requester_id, system, role, status, run_id, escalated) "
                    "VALUES ('alice', 'vpn', 'user', 'PENDING', 'run-9', true) RETURNING approval_id::text"
                )
            ).fetchone()
        )[0]
    inbox = PostgresApprovalInbox(db)
    assert [row["approval_id"] for row in await inbox.pending(escalated_only=True)] == [approval_id]
    async with inbox.begin() as workspace:
        assert await workspace.lock(approval_id) == ("run-9", "PENDING", True, "alice")
        assert await workspace.lock("missing") is None
        await workspace.record(approval_id, "dave", True, "Read only, please")
    assert await inbox.pending(escalated_only=False) == []
    async with db.connection() as conn:
        note = await (
            await conn.execute("SELECT decision_note FROM approvals WHERE approval_id::text = %s", (approval_id,))
        ).fetchone()
    assert note == ("Read only, please",)


async def test_a_new_version_is_numbered_after_the_last_and_an_audience_change_clears_cached_answers(db) -> None:
    from api.postgres import PostgresDocumentCatalog

    catalog = PostgresDocumentCatalog(db)
    await catalog.create_upload(
        "11111111-1111-1111-1111-111111111111",
        "22222222-2222-2222-2222-222222222222",
        "alice",
        "vpn.md",
        "originals/x",
        "text/plain",
        ["employees"],
    )
    number = await catalog.add_version(
        "11111111-1111-1111-1111-111111111111", "33333333-3333-3333-3333-333333333333", "originals/y", "text/plain"
    )
    assert number == 2
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO answer_cache (question, embedding, groups_key, answer, citations, version_ids) "
            "VALUES ('q', %s::vector, 'employees', 'a', '[]', ARRAY['22222222-2222-2222-2222-222222222222']::uuid[])",
            (vector_literal(vector(1)),),
        )
    await catalog.set_groups("11111111-1111-1111-1111-111111111111", ["employees", "contractors"])
    found = await catalog.get("11111111-1111-1111-1111-111111111111")
    assert sorted(found["groups"]) == ["contractors", "employees"]
    assert sorted(v["version_number"] for v in found["versions"]) == [1, 2]
    async with db.connection() as conn:
        assert (await (await conn.execute("SELECT count(*) FROM answer_cache")).fetchone()) == (0,)
