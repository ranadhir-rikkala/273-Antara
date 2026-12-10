import json
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from common import gcp
from common.models import LiveBinding, Provisioning

PRINCIPAL = "persona-alice@demo.iam.gserviceaccount.com"
BUCKET_IAM = "https://storage.googleapis.com/storage/v1/b/fin/iam"
INSTANCE = "https://compute.googleapis.com/compute/v1/projects/demo/zones/us-central1-a/instances/runner"
TOPIC = "https://pubsub.googleapis.com/v1/projects/demo/topics/payments"
DATASET = "https://bigquery.googleapis.com/bigquery/v2/projects/demo/datasets/ledger"


class FakeGoogle:
    def __init__(self, policy: dict | None = None, conflicts: int = 0) -> None:
        self.policy = policy or {"version": 3, "etag": "e1", "bindings": []}
        self.dataset = {"etag": "d1", "access": [{"role": "OWNER", "userByEmail": "grantor@demo"}]}
        self.conflicts = conflicts
        self.calls: list[tuple[str, str]] = []
        self.tokens: list[str] = []
        self.allowed: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("?")[0]
        self.calls.append((request.method, url))
        self.tokens.append(request.headers.get("authorization", ""))
        body = (
            json.loads(request.content)
            if request.content and request.method != "POST" or "json" in str(request.headers.get("content-type", ""))
            else {}
        )
        if url.endswith(":generateAccessToken"):
            return httpx.Response(200, json={"accessToken": "persona-token", "expireTime": "2099-01-01T00:00:00Z"})
        if "testPermissions" in url or url.endswith("testIamPermissions"):
            asked = request.url.params.get_list("permissions") or body.get("permissions", [])
            return httpx.Response(200, json={"permissions": [p for p in asked if p in self.allowed]})
        if url.startswith(DATASET):
            if request.method == "PATCH":
                if request.headers.get("if-match") != self.dataset["etag"]:
                    return httpx.Response(412, json={})
                self.dataset = {"etag": self.dataset["etag"] + "+", "access": body["access"]}
            return httpx.Response(200, json=self.dataset)
        if request.method in ("PUT", "POST") and (url == BUCKET_IAM or url.endswith("setIamPolicy")):
            policy = body.get("policy", body)
            if self.conflicts:
                self.conflicts -= 1
                return httpx.Response(412, json={})
            self.policy = {**policy, "etag": self.policy["etag"] + "+"}
            return httpx.Response(200, json=self.policy)
        return httpx.Response(200, json=self.policy)


def key() -> dict:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return {"client_email": "grantor@demo.iam.gserviceaccount.com", "private_key": pem, "private_key_id": "k1"}


def credentials(google: FakeGoogle) -> gcp.Credentials:
    google_with_token = TokenEndpoint(google)
    return gcp.Credentials(key(), lambda: httpx.AsyncClient(transport=httpx.MockTransport(google_with_token)))


class TokenEndpoint:
    def __init__(self, google: FakeGoogle) -> None:
        self.google = google
        self.assertions: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == gcp.TOKEN_URL:
            form = parse_qs(request.content.decode())
            self.assertions.append(jwt.decode(form["assertion"][0], options={"verify_signature": False}))
            return httpx.Response(200, json={"access_token": "grantor-token", "expires_in": 3600})
        return self.google(request)


def connector(kind: str, google: FakeGoogle) -> gcp.GoogleConnector:
    creds = credentials(google)
    return gcp.build(kind, creds, lambda: httpx.AsyncClient(transport=httpx.MockTransport(TokenEndpoint(google))))


def grant(connector_kind: str, locator: str, role: str = "read") -> Provisioning:
    return Provisioning("g-1", connector_kind, locator, PRINCIPAL, role)


async def test_a_bucket_grant_adds_the_persona_to_the_role_binding_once() -> None:
    google = FakeGoogle()
    bucket = connector("gcs", google)
    assert await bucket.grant(grant("gcs", "fin")) == "roles/storage.objectViewer on fin"
    assert google.policy["bindings"] == [
        {"role": "roles/storage.objectViewer", "members": [f"serviceAccount:{PRINCIPAL}"]}
    ]
    await bucket.grant(grant("gcs", "fin"))
    assert [call for call in google.calls if call[0] == "PUT"] == [("PUT", BUCKET_IAM)]
    assert google.tokens[-1] == "Bearer grantor-token"


async def test_a_revoke_removes_the_member_and_drops_an_empty_binding() -> None:
    member = f"serviceAccount:{PRINCIPAL}"
    google = FakeGoogle(
        {
            "version": 3,
            "etag": "e1",
            "bindings": [
                {"role": "roles/storage.objectAdmin", "members": [member]},
                {"role": "roles/storage.admin", "members": ["serviceAccount:grantor@demo"]},
            ],
        }
    )
    assert await connector("gcs", google).revoke(grant("gcs", "fin", "write")) is True
    assert google.policy["bindings"] == [{"role": "roles/storage.admin", "members": ["serviceAccount:grantor@demo"]}]
    assert await connector("gcs", google).revoke(grant("gcs", "fin", "write")) is False


async def test_a_conflicting_policy_write_is_retried_with_the_fresh_policy() -> None:
    google = FakeGoogle(conflicts=1)
    await connector("gcs", google).grant(grant("gcs", "fin"))
    assert len([call for call in google.calls if call[0] == "PUT"]) == 2
    assert google.policy["bindings"][0]["members"] == [f"serviceAccount:{PRINCIPAL}"]


async def test_a_policy_that_keeps_conflicting_gives_up() -> None:
    with pytest.raises(gcp.PolicyConflictError):
        await connector("gcs", FakeGoogle(conflicts=9)).grant(grant("gcs", "fin"))


async def test_the_vm_and_topic_use_their_own_policy_endpoints_and_roles() -> None:
    google = FakeGoogle()
    await connector("compute", google).grant(grant("compute", "demo/us-central1-a/runner", "write"))
    assert ("POST", f"{INSTANCE}/setIamPolicy") in google.calls
    assert google.policy["bindings"][0]["role"] == "roles/compute.osAdminLogin"
    google = FakeGoogle()
    await connector("pubsub", google).grant(grant("pubsub", "projects/demo/topics/payments"))
    assert ("POST", f"{TOPIC}:setIamPolicy") in google.calls
    assert google.policy["bindings"][0]["role"] == "roles/pubsub.subscriber"


async def test_a_dataset_grant_edits_the_access_list_with_its_etag() -> None:
    google = FakeGoogle()
    dataset = connector("bigquery", google)
    assert await dataset.grant(grant("bigquery", "demo/ledger/transactions")) == "READER on ledger"
    assert google.dataset["access"][-1] == {"role": "READER", "userByEmail": PRINCIPAL}
    await dataset.grant(grant("bigquery", "demo/ledger/transactions"))
    assert [call[0] for call in google.calls].count("PATCH") == 1
    assert await dataset.revoke(grant("bigquery", "demo/ledger/transactions")) is True
    assert google.dataset["access"] == [{"role": "OWNER", "userByEmail": "grantor@demo"}]
    assert await dataset.revoke(grant("bigquery", "demo/ledger/transactions")) is False


async def test_checking_access_asks_google_as_the_persona() -> None:
    google = FakeGoogle()
    google.allowed = ["storage.objects.get"]
    bucket = connector("gcs", google)
    assert await bucket.check(grant("gcs", "fin")) is True
    assert await bucket.check(grant("gcs", "fin", "write")) is False
    assert google.tokens[-1] == "Bearer persona-token"
    assert (
        "POST",
        f"https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{PRINCIPAL}:generateAccessToken",
    ) in google.calls
    google.allowed = ["bigquery.tables.getData"]
    assert await connector("bigquery", google).check(grant("bigquery", "demo/ledger/transactions")) is True


async def test_the_grantor_token_is_signed_for_the_token_endpoint_and_cached() -> None:
    google = FakeGoogle()
    endpoint = TokenEndpoint(google)
    creds = gcp.Credentials(key(), lambda: httpx.AsyncClient(transport=httpx.MockTransport(endpoint)))
    assert await creds.token() == await creds.token() == "grantor-token"
    [claims] = endpoint.assertions
    assert (claims["iss"], claims["aud"], claims["scope"]) == (
        "grantor@demo.iam.gserviceaccount.com",
        gcp.TOKEN_URL,
        gcp.SCOPE,
    )


async def test_the_vm_check_reads_the_live_instance_policy_as_the_grantor() -> None:
    google = FakeGoogle()
    vm = connector("compute", google)
    assert await vm.check(grant("compute", "demo/us-central1-a/runner")) is False
    await vm.grant(grant("compute", "demo/us-central1-a/runner"))
    assert await vm.check(grant("compute", "demo/us-central1-a/runner")) is True
    assert await vm.check(grant("compute", "demo/us-central1-a/runner", "write")) is False
    assert ("GET", f"{INSTANCE}/getIamPolicy") in google.calls
    assert not any(url.endswith(("testIamPermissions", ":generateAccessToken")) for _, url in google.calls)
    assert set(google.tokens) == {"Bearer grantor-token"}


def test_principals_become_iam_members_and_bare_logins_are_refused() -> None:
    assert gcp.member(PRINCIPAL) == f"serviceAccount:{PRINCIPAL}"
    assert gcp.member("maya@northwind.example") == "user:maya@northwind.example"
    with pytest.raises(ValueError, match="cloud identity"):
        gcp.member("alice")


def test_connectors_are_built_only_when_the_grantor_key_is_mounted(tmp_path) -> None:
    assert gcp.from_key_file(tmp_path / "key.json") == {}
    (tmp_path / "key.json").write_text(json.dumps(key()))
    assert sorted(gcp.from_key_file(tmp_path / "key.json")) == ["bigquery", "compute", "gcs", "pubsub"]


async def test_the_live_holders_of_a_policy_are_read_back_as_access_levels() -> None:
    google = FakeGoogle(
        {
            "version": 3,
            "etag": "e1",
            "bindings": [
                {"role": "roles/storage.objectViewer", "members": [f"serviceAccount:{PRINCIPAL}", "user:kim@corp.com"]},
                {"role": "roles/storage.objectAdmin", "members": ["projectEditor:demo", "group:eng@corp.com"]},
                {"role": "roles/storage.admin", "members": ["serviceAccount:grantor@demo"]},
                {"role": "roles/storage.objectViewer", "members": ["user:x@corp.com"], "condition": {"title": "t"}},
            ],
        }
    )
    assert await connector("gcs", google).bindings("fin") == [
        LiveBinding(PRINCIPAL, "read", "roles/storage.objectViewer"),
        LiveBinding("kim@corp.com", "read", "roles/storage.objectViewer"),
    ]
    google.dataset["access"] += [
        {"role": "roles/bigquery.dataEditor", "userByEmail": PRINCIPAL},
        {"role": "READER", "specialGroup": "projectReaders"},
    ]
    assert await connector("bigquery", google).bindings("demo/ledger/transactions") == [
        LiveBinding(PRINCIPAL, "write", "WRITER")
    ]


async def test_a_binding_found_live_can_be_removed_without_a_grant_record() -> None:
    google = FakeGoogle({"version": 3, "etag": "e1", "bindings": []})
    topic = connector("pubsub", google)
    await topic.grant(grant("pubsub", "projects/demo/topics/payments", "write"))
    [found] = await topic.bindings("projects/demo/topics/payments")
    assert found == LiveBinding(PRINCIPAL, "write", "roles/pubsub.publisher")
    assert await topic.unbind("projects/demo/topics/payments", found) is True
    assert google.policy["bindings"] == []
    assert await topic.unbind("projects/demo/topics/payments", found) is False
