from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
KUBERNETES_API = "https://kubernetes.default.svc"
RBAC = "rbac.authorization.k8s.io"
CLUSTER_ROLES = {"read": "view", "write": "edit"}
ALREADY_EXISTS = 409
NOT_FOUND = 404


def binding_name(grant_id: str) -> str:
    return f"antara-grant-{grant_id}"


class KubernetesRbacConnector:
    def __init__(self, namespace: str, client: Callable[[], httpx.AsyncClient]) -> None:
        self.namespace = namespace
        self._client = client

    @classmethod
    def in_cluster(cls, account: Path = SERVICE_ACCOUNT) -> "KubernetesRbacConnector | None":
        token, namespace = account / "token", account / "namespace"
        if not token.exists() or not namespace.exists():
            return None

        def client() -> httpx.AsyncClient:
            return httpx.AsyncClient(
                base_url=KUBERNETES_API,
                verify=str(account / "ca.crt"),
                headers={"Authorization": f"Bearer {token.read_text().strip()}"},
                timeout=10,
            )

        return cls(namespace.read_text().strip(), client)

    def _bindings(self) -> str:
        return f"/apis/{RBAC}/v1/namespaces/{self.namespace}/rolebindings"

    async def grant(self, grant_id: str, user_id: str, role: str) -> str:
        name = binding_name(grant_id)
        body: dict[str, Any] = {
            "apiVersion": f"{RBAC}/v1",
            "kind": "RoleBinding",
            "metadata": {"name": name, "labels": {"antara.dev/grant": grant_id, "antara.dev/user": user_id}},
            "roleRef": {"apiGroup": RBAC, "kind": "ClusterRole", "name": CLUSTER_ROLES.get(role, "view")},
            "subjects": [{"apiGroup": RBAC, "kind": "User", "name": user_id}],
        }
        async with self._client() as client:
            response = await client.post(self._bindings(), json=body)
        if response.status_code != ALREADY_EXISTS:
            response.raise_for_status()
        return name

    async def revoke(self, grant_id: str) -> bool:
        async with self._client() as client:
            response = await client.delete(f"{self._bindings()}/{binding_name(grant_id)}")
        if response.status_code == NOT_FOUND:
            return False
        response.raise_for_status()
        return True
