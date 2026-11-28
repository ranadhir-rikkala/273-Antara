import asyncio

import pytest

from api.ops.adapters import SocketEgressProbe


async def test_probe_reports_a_listening_port_as_reachable_and_a_closed_one_as_blocked() -> None:
    server = await asyncio.start_server(lambda reader, writer: writer.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        reachable, detail, ms = await SocketEgressProbe(timeout=1).connect("127.0.0.1", port)
        assert (reachable, detail) == (True, "connected") and ms >= 0
    reachable, detail, _ = await SocketEgressProbe(timeout=1).connect("127.0.0.1", port)
    assert (reachable, detail) == (False, "connection refused")


def test_probe_explains_every_way_a_connection_fails() -> None:
    explain = SocketEgressProbe.explain
    assert explain(
        OSError("Multiple exceptions: [Errno 111] Connect call failed, [Errno 101] Network is unreachable")
    ) == ("connection refused")
    assert explain(OSError(101, "Network is unreachable")) == "network unreachable"
    assert explain(OSError(-2, "Name or service not known")) == "Name or service not known"
    assert explain(OSError()) == "OSError"


async def test_probe_gives_up_after_its_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never_answers(host: str, port: int) -> None:
        await asyncio.sleep(60)

    # A black-hole address is not portable: Docker Desktop's proxy accepts any outbound connect.
    monkeypatch.setattr(asyncio, "open_connection", never_answers)
    reachable, detail, ms = await SocketEgressProbe(timeout=0.2).connect("10.255.255.1", 443)
    assert (reachable, detail) == (False, "no answer within 0.2 s") and ms >= 150


async def test_probe_resolves_names_and_literal_addresses() -> None:
    probe = SocketEgressProbe(timeout=1)
    assert await probe.resolve("127.0.0.1") == "127.0.0.1"
    assert await probe.resolve("localhost") in {"127.0.0.1", "::1"}
    assert await probe.resolve("no-such-host.invalid") is None


async def test_probe_fetches_the_first_bytes_of_a_plain_http_page() -> None:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nServer: test\r\n\r\n<title>Hi</title>")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        raw, certificate = await SocketEgressProbe(timeout=1).fetch("localhost", "127.0.0.1", port)
    assert raw.startswith(b"HTTP/1.1 200 OK") and b"<title>Hi</title>" in raw and certificate is None


async def test_probe_returns_nothing_when_the_fetch_fails() -> None:
    assert await SocketEgressProbe(timeout=0.2).fetch("x", "127.0.0.1", 9) == (b"", None)
