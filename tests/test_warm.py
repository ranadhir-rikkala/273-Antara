import httpx
import pytest

from scripts.warm import wait_for_api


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
