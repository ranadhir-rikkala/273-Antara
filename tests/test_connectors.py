import json

import httpx
import pytest

from common.connectors import KubernetesRbacConnector

BINDINGS = "/apis/rbac.authorization.k8s.io/v1/namespaces/antara/rolebindings"


def connector(status: int, seen: list) -> KubernetesRbacConnector:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        return httpx.Response(status, json={})

    transport = httpx.MockTransport(answer)
    return KubernetesRbacConnector("antara", lambda: httpx.AsyncClient(base_url="https://k8s", transport=transport))


async def test_a_grant_binds_the_person_to_the_cluster_role_for_that_level() -> None:
    seen: list = []
    assert await connector(201, seen).grant("g-1", "alice", "write") == "antara-grant-g-1"
    [(method, path, body)] = seen
    assert (method, path, body["metadata"]["name"]) == ("POST", BINDINGS, "antara-grant-g-1")
    assert body["roleRef"] == {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "edit"}
    assert body["subjects"] == [{"apiGroup": "rbac.authorization.k8s.io", "kind": "User", "name": "alice"}]
    assert body["metadata"]["labels"] == {"antara.dev/grant": "g-1", "antara.dev/user": "alice"}


async def test_read_access_uses_the_view_role_and_a_repeated_grant_is_harmless() -> None:
    seen: list = []
    assert await connector(409, seen).grant("g-2", "alice", "read") == "antara-grant-g-2"
    assert seen[0][2]["roleRef"]["name"] == "view"


async def test_revoking_deletes_the_binding_and_a_missing_binding_is_fine() -> None:
    seen: list = []
    assert await connector(200, seen).revoke("g-1") is True
    assert seen == [("DELETE", f"{BINDINGS}/antara-grant-g-1", None)]
    assert await connector(404, []).revoke("g-1") is False


async def test_other_failures_are_raised_so_the_activity_retries() -> None:
    with pytest.raises(httpx.HTTPStatusError):
        await connector(403, []).grant("g-3", "alice", "read")
    with pytest.raises(httpx.HTTPStatusError):
        await connector(500, []).revoke("g-3")


def test_outside_kubernetes_there_is_no_connector(tmp_path) -> None:
    assert KubernetesRbacConnector.in_cluster(tmp_path) is None
    (tmp_path / "token").write_text("token")
    (tmp_path / "namespace").write_text("antara\n")
    assert KubernetesRbacConnector.in_cluster(tmp_path).namespace == "antara"
