import json
from pathlib import Path

import httpx
import pytest

from scripts.warm import CATALOG, Samples, plain_question, plan, wait_for_api


def refusing(times: int) -> httpx.MockTransport:
    calls = {"n": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= times:
            raise httpx.ConnectError("Connection refused", request=request)
        return httpx.Response(200, json={"ok": True})

    return httpx.MockTransport(handle)


async def test_waits_until_the_api_accepts_connections() -> None:
    async with httpx.AsyncClient(base_url="http://api:8000", transport=refusing(3)) as client:
        assert await wait_for_api(client, attempts=5, pause=0) == 4


async def test_gives_up_when_the_api_never_answers() -> None:
    async with httpx.AsyncClient(base_url="http://api:8000", transport=refusing(10)) as client:
        with pytest.raises(httpx.ConnectError):
            await wait_for_api(client, attempts=3, pause=0)


WARM = json.loads((Path(__file__).resolve().parent.parent / "api" / "static" / "warm-questions.json").read_text())


def test_each_demo_question_is_warmed_with_its_persons_groups_under_a_warm_account() -> None:
    samples = Samples(json.loads(CATALOG.read_text()), WARM["questions"])
    jobs = plan(samples, browse=False)
    groups = dict(samples.users)
    for user, questions in WARM["questions"].items():
        for question in questions:
            assert (f"warm-{user}", groups[user], question) in jobs
    assert all(user.startswith("warm-") for user, _, _ in jobs)


@pytest.mark.parametrize("question", [q for questions in WARM["questions"].values() for q in questions])
def test_a_demo_question_is_answered_without_filing_anything(question: str) -> None:
    assert plain_question(question)
