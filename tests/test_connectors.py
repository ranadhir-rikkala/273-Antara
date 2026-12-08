import json

import httpx
import pytest

from common.connectors import KubernetesRbacConnector
from common.models import Provisioning

BINDINGS = "/apis/rbac.authorization.k8s.io/v1/namespaces/antara/rolebindings"
PRINCIPAL = "persona-alice@demo.iam.gserviceaccount.com"


def connector(status: int, seen: list, answer: dict | None = None) -> KubernetesRbacConnector:
    def reply(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        return httpx.Response(status, json=answer or {})

    transport = httpx.MockTransport(reply)
    return KubernetesRbacConnector("antara", lambda: httpx.AsyncClient(base_url="https://k8s", transport=transport))


def grant(role: str = "write", locator: str = "") -> Provisioning:
    return Provisioning("g-1", "kubernetes", locator, PRINCIPAL, role)


async def test_a_grant_binds_the_person_s_identity_to_the_cluster_role_for_that_level() -> None:
    seen: list = []
    assert await connector(201, seen).grant(grant()) == "antara-grant-g-1"
    [(method, path, body)] = seen
    assert (method, path, body["metadata"]["name"]) == ("POST", BINDINGS, "antara-grant-g-1")
    assert body["roleRef"] == {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "edit"}
    assert body["subjects"] == [{"apiGroup": "rbac.authorization.k8s.io", "kind": "User", "name": PRINCIPAL}]
    assert body["metadata"]["labels"] == {"antara.dev/grant": "g-1"}
    assert body["metadata"]["annotations"] == {"antara.dev/principal": PRINCIPAL}


async def test_read_access_uses_the_view_role_the_locator_picks_the_namespace_and_repeats_are_harmless() -> None:
    seen: list = []
    assert await connector(409, seen).grant(grant("read", "payments")) == "antara-grant-g-1"
    assert seen[0][1] == "/apis/rbac.authorization.k8s.io/v1/namespaces/payments/rolebindings"
    assert seen[0][2]["roleRef"]["name"] == "view"


async def test_revoking_deletes_the_binding_and_a_missing_binding_is_fine() -> None:
    seen: list = []
    assert await connector(200, seen).revoke(grant()) is True
    assert seen == [("DELETE", f"{BINDINGS}/antara-grant-g-1", None)]
    assert await connector(404, []).revoke(grant()) is False


async def test_checking_asks_the_api_server_whether_the_person_may_act() -> None:
    seen: list = []
    assert await connector(201, seen, {"status": {"allowed": True}}).check(grant()) is True
    [(method, path, body)] = seen
    assert (method, path) == ("POST", "/apis/authorization.k8s.io/v1/subjectaccessreviews")
    assert body["spec"] == {
        "user": PRINCIPAL,
        "resourceAttributes": {"verb": "create", "group": "apps", "resource": "deployments", "namespace": "antara"},
    }
    assert await connector(201, [], {"status": {"allowed": False}}).check(grant("read")) is False


async def test_other_failures_are_raised_so_the_activity_retries() -> None:
    with pytest.raises(httpx.HTTPStatusError):
        await connector(403, []).grant(grant())
    with pytest.raises(httpx.HTTPStatusError):
        await connector(500, []).revoke(grant())


def test_outside_kubernetes_there_is_no_connector(tmp_path) -> None:
    assert KubernetesRbacConnector.in_cluster(tmp_path) is None
    (tmp_path / "token").write_text("token")
    (tmp_path / "namespace").write_text("antara\n")
    assert KubernetesRbacConnector.in_cluster(tmp_path).namespace == "antara"
