from api.directory.postgres import CachedDirectory
from tests.fakes import FakeDirectory


async def test_lookups_are_cached_for_a_few_seconds() -> None:
    now = [100.0]
    inner = FakeDirectory()
    directory = CachedDirectory(inner, ttl_seconds=5, clock=lambda: now[0])
    first = await directory.get("alice")
    await directory.get("alice")
    now[0] += 6
    inner.entries["alice"].groups = ["employees", "managers"]
    later = await directory.get("alice")
    assert (first.groups, later.groups, inner.lookups) == (["employees"], ["employees", "managers"], 2)
    assert len(await directory.all()) == len(inner.entries)


async def test_unknown_people_are_cached_too() -> None:
    inner = FakeDirectory()
    directory = CachedDirectory(inner, ttl_seconds=5, clock=lambda: 0.0)
    assert await directory.get("svc") is None
    assert await directory.get("svc") is None
    assert inner.lookups == 1
