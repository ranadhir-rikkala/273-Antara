from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from common.models import LiveBinding, Provisioning

SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
KUBERNETES_API = "https://kubernetes.default.svc"
RBAC = "rbac.authorization.k8s.io"
CLUSTER_ROLES = {"read": "view", "write": "edit"}
CHECKS = {
    "read": {"verb": "list", "group": "", "resource": "pods"},
    "write": {"verb": "create", "group": "apps", "resource": "deployments"},
}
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

    def _bindings(self, namespace: str) -> str:
        return f"/apis/{RBAC}/v1/namespaces/{namespace}/rolebindings"

    def _namespace(self, provisioning: Provisioning) -> str:
        return provisioning.locator or self.namespace

    async def grant(self, provisioning: Provisioning) -> str:
        name = binding_name(provisioning.grant_id)
        body: dict[str, Any] = {
            "apiVersion": f"{RBAC}/v1",
            "kind": "RoleBinding",
            "metadata": {
                "name": name,
                "labels": {"antara.dev/grant": provisioning.grant_id},
                "annotations": {"antara.dev/principal": provisioning.principal},
            },
            "roleRef": {"apiGroup": RBAC, "kind": "ClusterRole", "name": CLUSTER_ROLES.get(provisioning.role, "view")},
            "subjects": [{"apiGroup": RBAC, "kind": "User", "name": provisioning.principal}],
        }
        async with self._client() as client:
            response = await client.post(self._bindings(self._namespace(provisioning)), json=body)
        if response.status_code != ALREADY_EXISTS:
            response.raise_for_status()
        return name

    async def revoke(self, provisioning: Provisioning) -> bool:
        return await self._delete(self._namespace(provisioning), binding_name(provisioning.grant_id))

    async def bindings(self, locator: str) -> list[LiveBinding]:
        async with self._client() as client:
            response = await client.get(self._bindings(locator or self.namespace))
        levels = {role: level for level, role in CLUSTER_ROLES.items()}
        return [
            LiveBinding(subject["name"], levels[item["roleRef"]["name"]], item["metadata"]["name"])
            for item in response.raise_for_status().json().get("items", [])
            if item["roleRef"].get("kind") == "ClusterRole" and item["roleRef"].get("name") in levels
            for subject in item.get("subjects") or []
            if subject.get("kind") == "User"
        ]

    async def unbind(self, locator: str, binding: LiveBinding) -> bool:
        return await self._delete(locator or self.namespace, binding.handle)

    async def _delete(self, namespace: str, name: str) -> bool:
        async with self._client() as client:
            response = await client.delete(f"{self._bindings(namespace)}/{name}")
        if response.status_code == NOT_FOUND:
            return False
        response.raise_for_status()
        return True

    async def check(self, provisioning: Provisioning) -> bool:
        attributes = {**CHECKS.get(provisioning.role, CHECKS["read"]), "namespace": self._namespace(provisioning)}
        review = {
            "apiVersion": "authorization.k8s.io/v1",
            "kind": "SubjectAccessReview",
            "spec": {"user": provisioning.principal, "resourceAttributes": attributes},
        }
        async with self._client() as client:
            response = await client.post("/apis/authorization.k8s.io/v1/subjectaccessreviews", json=review)
        return bool(response.raise_for_status().json().get("status", {}).get("allowed"))
