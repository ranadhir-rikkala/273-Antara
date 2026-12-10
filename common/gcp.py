import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx
import jwt

from common.models import LiveBinding, Provisioning

TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
IAM_CREDENTIALS = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts"
STORAGE = "https://storage.googleapis.com/storage/v1/b"
COMPUTE = "https://compute.googleapis.com/compute/v1/projects"
PUBSUB = "https://pubsub.googleapis.com/v1"
BIGQUERY = "https://bigquery.googleapis.com/bigquery/v2/projects"
GRANTOR_KEY = Path("/var/run/secrets/antara-grantor/key.json")
JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
CONFLICT = (409, 412)
ATTEMPTS = 3
TOKEN_LIFETIME = 3600
TOKEN_SLACK = 60
LEGACY_DATASET_ROLES = {
    "roles/bigquery.dataViewer": "READER",
    "roles/bigquery.dataEditor": "WRITER",
    "roles/bigquery.dataOwner": "OWNER",
}

Client = Callable[[], httpx.AsyncClient]
Request = tuple[str, str, Any]


class PolicyConflictError(Exception):
    pass


def member(principal: str) -> str:
    if principal.endswith(".gserviceaccount.com"):
        return f"serviceAccount:{principal}"
    if "@" in principal:
        return f"user:{principal}"
    raise ValueError(f"{principal} has no cloud identity in the directory")


def principal_of(member_name: str) -> str | None:
    kind, _, who = member_name.partition(":")
    return who if kind in ("serviceAccount", "user") and who else None


def _short(locator: str) -> str:
    return locator.rsplit("/", 1)[-1]


class Credentials:
    def __init__(self, key: Mapping[str, str], client: Client, clock: Callable[[], float] = time.time) -> None:
        self._key = key
        self._client = client
        self._clock = clock
        self._token: str | None = None
        self._expires = 0.0

    async def token(self) -> str:
        now = self._clock()
        if self._token and now < self._expires - TOKEN_SLACK:
            return self._token
        claims = {
            "iss": self._key["client_email"],
            "scope": SCOPE,
            "aud": TOKEN_URL,
            "iat": int(now),
            "exp": int(now) + TOKEN_LIFETIME,
        }
        headers = {"kid": self._key.get("private_key_id", "")}
        assertion = jwt.encode(claims, self._key["private_key"], algorithm="RS256", headers=headers)
        async with self._client() as client:
            response = await client.post(TOKEN_URL, data={"grant_type": JWT_BEARER, "assertion": assertion})
        body = response.raise_for_status().json()
        self._token, self._expires = body["access_token"], now + body.get("expires_in", TOKEN_LIFETIME)
        return self._token

    async def impersonate(self, email: str) -> str:
        headers = {"Authorization": f"Bearer {await self.token()}"}
        body = {"scope": [SCOPE], "lifetime": "300s"}
        async with self._client() as client:
            response = await client.post(f"{IAM_CREDENTIALS}/{email}:generateAccessToken", json=body, headers=headers)
        return response.raise_for_status().json()["accessToken"]


class GoogleConnector:
    roles: Mapping[str, str] = {}
    checks: Mapping[str, str] = {}

    def __init__(self, credentials: Credentials, client: Client) -> None:
        self._credentials = credentials
        self._client = client

    def handle(self, provisioning: Provisioning) -> str:
        return f"{self.roles[provisioning.role]} on {_short(provisioning.locator)}"

    async def grant(self, provisioning: Provisioning) -> str:
        await self._change(provisioning, add=True)
        return self.handle(provisioning)

    async def revoke(self, provisioning: Provisioning) -> bool:
        return await self._change(provisioning, add=False)

    async def check(self, provisioning: Provisioning) -> bool:
        member(provisioning.principal)
        permission = self.checks[provisioning.role]
        token = await self._credentials.impersonate(provisioning.principal)
        method, url, body = self.test_request(provisioning.locator, permission)
        async with self._client() as client:
            response = await client.request(method, url, json=body, headers={"Authorization": f"Bearer {token}"})
        return permission in response.raise_for_status().json().get("permissions", [])

    async def bindings(self, locator: str) -> list[LiveBinding]:
        headers = {"Authorization": f"Bearer {await self._credentials.token()}"}
        async with self._client() as client:
            document = await self._read(client, locator, headers)
        return self.holders(document)

    async def unbind(self, locator: str, binding: LiveBinding) -> bool:
        return await self._change(Provisioning("", "", locator, binding.principal, binding.role), add=False)

    def holders(self, document: dict[str, Any]) -> list[LiveBinding]:
        raise NotImplementedError

    async def _read(self, client: httpx.AsyncClient, locator: str, headers: dict[str, str]) -> dict[str, Any]:
        method, url, _ = self.read_request(locator)
        return (await client.request(method, url, headers=headers)).raise_for_status().json()

    async def _change(self, provisioning: Provisioning, add: bool) -> bool:
        for _ in range(ATTEMPTS):
            headers = {"Authorization": f"Bearer {await self._credentials.token()}"}
            async with self._client() as client:
                document = await self._read(client, provisioning.locator, headers)
                if not self.edit(document, provisioning, add):
                    return False
                method, url, body = self.write_request(provisioning.locator, document)
                response = await client.request(
                    method, url, json=body, headers={**headers, **self.write_headers(document)}
                )
            if response.status_code not in CONFLICT:
                response.raise_for_status()
                return True
        raise PolicyConflictError(f"The access policy on {provisioning.locator} kept changing; try again")

    def write_headers(self, document: dict[str, Any]) -> dict[str, str]:
        return {}

    def read_request(self, locator: str) -> Request:
        raise NotImplementedError

    def write_request(self, locator: str, document: dict[str, Any]) -> Request:
        raise NotImplementedError

    def test_request(self, locator: str, permission: str) -> Request:
        raise NotImplementedError

    def edit(self, document: dict[str, Any], provisioning: Provisioning, add: bool) -> bool:
        raise NotImplementedError


class IamPolicyConnector(GoogleConnector):
    def holders(self, document: dict[str, Any]) -> list[LiveBinding]:
        levels = {role: level for level, role in self.roles.items()}
        return [
            LiveBinding(who, levels[binding["role"]], binding["role"])
            for binding in document.get("bindings", [])
            if binding["role"] in levels and "condition" not in binding
            for name in binding.get("members", [])
            if (who := principal_of(name))
        ]

    def edit(self, document: dict[str, Any], provisioning: Provisioning, add: bool) -> bool:
        who, role = member(provisioning.principal), self.roles[provisioning.role]
        bindings = document.setdefault("bindings", [])
        binding = next((item for item in bindings if item["role"] == role and "condition" not in item), None)
        if add:
            if binding is not None and who in binding["members"]:
                return False
            if binding is None:
                bindings.append({"role": role, "members": [who]})
            else:
                binding["members"].append(who)
            return True
        if binding is None or who not in binding["members"]:
            return False
        binding["members"].remove(who)
        if not binding["members"]:
            bindings.remove(binding)
        return True


class BucketConnector(IamPolicyConnector):
    roles = {"read": "roles/storage.objectViewer", "write": "roles/storage.objectAdmin"}
    checks = {"read": "storage.objects.get", "write": "storage.objects.create"}

    def read_request(self, locator: str) -> Request:
        return "GET", f"{STORAGE}/{locator}/iam?optionsRequestedPolicyVersion=3", None

    def write_request(self, locator: str, document: dict[str, Any]) -> Request:
        return "PUT", f"{STORAGE}/{locator}/iam", document

    def test_request(self, locator: str, permission: str) -> Request:
        return "GET", f"{STORAGE}/{locator}/iam/testPermissions?permissions={permission}", None


class InstanceConnector(IamPolicyConnector):
    roles = {"read": "roles/compute.osLogin", "write": "roles/compute.osAdminLogin"}

    async def check(self, provisioning: Provisioning) -> bool:
        who, role = member(provisioning.principal), self.roles[provisioning.role]
        headers = {"Authorization": f"Bearer {await self._credentials.token()}"}
        async with self._client() as client:
            policy = await self._read(client, provisioning.locator, headers)
        return any(item["role"] == role and who in item.get("members", []) for item in policy.get("bindings", []))

    @staticmethod
    def _base(locator: str) -> str:
        project, zone, instance = locator.split("/")
        return f"{COMPUTE}/{project}/zones/{zone}/instances/{instance}"

    def read_request(self, locator: str) -> Request:
        return "GET", f"{self._base(locator)}/getIamPolicy?optionsRequestedPolicyVersion=3", None

    def write_request(self, locator: str, document: dict[str, Any]) -> Request:
        return "POST", f"{self._base(locator)}/setIamPolicy", {"policy": document}


class TopicConnector(IamPolicyConnector):
    roles = {"read": "roles/pubsub.subscriber", "write": "roles/pubsub.publisher"}
    checks = {"read": "pubsub.topics.attachSubscription", "write": "pubsub.topics.publish"}

    def read_request(self, locator: str) -> Request:
        return "GET", f"{PUBSUB}/{locator}:getIamPolicy?options.requestedPolicyVersion=3", None

    def write_request(self, locator: str, document: dict[str, Any]) -> Request:
        return "POST", f"{PUBSUB}/{locator}:setIamPolicy", {"policy": document}

    def test_request(self, locator: str, permission: str) -> Request:
        return "POST", f"{PUBSUB}/{locator}:testIamPermissions", {"permissions": [permission]}


class DatasetConnector(GoogleConnector):
    roles = {"read": "READER", "write": "WRITER"}
    checks = {"read": "bigquery.tables.getData", "write": "bigquery.tables.updateData"}

    @staticmethod
    def _dataset(locator: str) -> str:
        project, dataset, _ = locator.split("/")
        return f"{BIGQUERY}/{project}/datasets/{dataset}"

    def handle(self, provisioning: Provisioning) -> str:
        return f"{self.roles[provisioning.role]} on {provisioning.locator.split('/')[1]}"

    def holders(self, document: dict[str, Any]) -> list[LiveBinding]:
        levels = {role: level for level, role in self.roles.items()}
        found = []
        for entry in document.get("access", []):
            role = LEGACY_DATASET_ROLES.get(entry.get("role", ""), entry.get("role"))
            if entry.get("userByEmail") and role in levels:
                found.append(LiveBinding(entry["userByEmail"], levels[role], role))
        return found

    def read_request(self, locator: str) -> Request:
        return "GET", self._dataset(locator), None

    def write_request(self, locator: str, document: dict[str, Any]) -> Request:
        return "PATCH", self._dataset(locator), {"access": document["access"]}

    def write_headers(self, document: dict[str, Any]) -> dict[str, str]:
        return {"If-Match": document["etag"]}

    def test_request(self, locator: str, permission: str) -> Request:
        project, dataset, table = locator.split("/")
        return (
            "POST",
            f"{BIGQUERY}/{project}/datasets/{dataset}/tables/{table}:testIamPermissions",
            {"permissions": [permission]},
        )

    def edit(self, document: dict[str, Any], provisioning: Provisioning, add: bool) -> bool:
        member(provisioning.principal)
        role = self.roles[provisioning.role]
        access = document.setdefault("access", [])

        def mine(entry: dict[str, Any]) -> bool:
            granted = LEGACY_DATASET_ROLES.get(entry.get("role", ""), entry.get("role"))
            return entry.get("userByEmail") == provisioning.principal and granted == role

        present = any(mine(entry) for entry in access)
        if add == present:
            return False
        document["access"] = (
            [*access, {"role": role, "userByEmail": provisioning.principal}]
            if add
            else [e for e in access if not mine(e)]
        )
        return True


KINDS: dict[str, type[GoogleConnector]] = {
    "gcs": BucketConnector,
    "bigquery": DatasetConnector,
    "compute": InstanceConnector,
    "pubsub": TopicConnector,
}


def build(kind: str, credentials: Credentials, client: Client) -> GoogleConnector:
    return KINDS[kind](credentials, client)


def from_key_file(path: Path = GRANTOR_KEY) -> dict[str, GoogleConnector]:
    if not path.exists():
        return {}

    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=15)

    credentials = Credentials(json.loads(path.read_text()), client)
    return {kind: build(kind, credentials, client) for kind in KINDS}
