import httpx
import pytest

from scripts import warm


def flaky_api(refusals: int) -> tuple[httpx.MockTransport, list[str]]:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) <= refusals:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"status": "ok"})

    return httpx.MockTransport(handle), calls


async def test_waits_for_the_api_while_a_new_pod_cannot_reach_it_yet() -> None:
    transport, calls = flaky_api(refusals=3)
    async with httpx.AsyncClient(base_url="http://api:8000", transport=transport) as client:
        await warm.wait_for_api(client, attempts=5, pause=0)
    assert calls == ["/healthz"] * 4


async def test_gives_up_when_the_api_never_answers() -> None:
    transport, calls = flaky_api(refusals=10)
    async with httpx.AsyncClient(base_url="http://api:8000", transport=transport) as client:
        with pytest.raises(httpx.ConnectError):
            await warm.wait_for_api(client, attempts=3, pause=0)
    assert len(calls) == 3
