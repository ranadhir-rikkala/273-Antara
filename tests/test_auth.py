from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

from api.auth import claimed_user, groups_from_claims
from common.models import UserContext


def test_keycloak_group_paths_become_plain_names() -> None:
    claims = {"groups": ["/employees", "/org/managers", "managers", "/"]}
    assert groups_from_claims(claims) == ["employees", "managers"]


def test_header_mode_reads_user_and_groups() -> None:
    user = claimed_user(authorization="", x_user_id="alice", x_user_groups="employees, managers")
    assert user.user_id == "alice"
    assert user.groups == ["employees", "managers"]


def test_header_mode_requires_a_user() -> None:
    with pytest.raises(HTTPException) as error:
        claimed_user(authorization="", x_user_id="", x_user_groups="")
    assert error.value.status_code == 401


def _token(key, claims: dict) -> str:
    import jwt

    return jwt.encode(claims, key, algorithm="RS256")


def test_oidc_mode_accepts_valid_tokens_and_rejects_bad_ones(monkeypatch) -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa

    from api import auth
    from common.config import settings

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class SigningKey:
        key = private_key.public_key()

    class Keys:
        def get_signing_key_from_jwt(self, token: str) -> SigningKey:
            return SigningKey()

    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "oidc_issuer", "http://keycloak/realms/antara")
    monkeypatch.setattr(settings, "oidc_client_id", "antara-web")
    monkeypatch.setattr(auth, "_jwks", lambda: Keys())
    good = _token(
        private_key,
        {"iss": settings.oidc_issuer, "azp": "antara-web", "preferred_username": "carol", "groups": ["/managers"]},
    )
    user = auth.claimed_user(authorization=f"Bearer {good}", x_user_id="", x_user_groups="")
    assert user.user_id == "carol" and user.groups == ["managers"]
    wrong_client = _token(private_key, {"iss": settings.oidc_issuer, "azp": "other", "sub": "x"})
    for header in ("", "Basic abc", f"Bearer {wrong_client}"):
        with pytest.raises(HTTPException) as error:
            auth.claimed_user(authorization=header, x_user_id="", x_user_groups="")
        assert error.value.status_code == 401


def test_jwks_url_defaults_to_the_issuer(monkeypatch) -> None:
    from api import auth
    from common.config import settings

    monkeypatch.setattr(settings, "oidc_issuer", "http://keycloak/realms/antara")
    monkeypatch.setattr(settings, "oidc_jwks_url", "")
    auth._jwks.cache_clear()
    assert auth._jwks().uri == "http://keycloak/realms/antara/protocol/openid-connect/certs"
    auth._jwks.cache_clear()


@pytest.fixture
def password_mode(monkeypatch):
    from common.config import settings
    from common.passwords import hash_password

    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "session_secret", "s" * 32)
    monkeypatch.setattr(settings, "service_token", "t" * 32)
    monkeypatch.setattr(
        settings,
        "login_users",
        {
            "alice": {"groups": ["employees"], "password": hash_password("alice-pw", iterations=1000)},
            "erin": {"groups": ["operators"], "password": hash_password("erin-pw", iterations=1000)},
        },
    )
    return settings


def test_login_checks_the_password_and_takes_groups_from_the_server(password_mode) -> None:
    from api.auth import login

    assert login("alice", "alice-pw") == UserContext(user_id="alice", groups=["employees"])
    assert login("alice", "erin-pw") is None
    assert login("mallory", "alice-pw") is None


def test_login_is_off_outside_password_mode(password_mode, monkeypatch) -> None:
    from api.auth import login

    monkeypatch.setattr(password_mode, "auth_mode", "headers")
    assert login("alice", "alice-pw") is None


def test_a_session_cookie_identifies_the_user_and_ignores_identity_headers(password_mode) -> None:
    from api.auth import issue_session

    session = issue_session(UserContext(user_id="alice", groups=["employees"]))
    user = claimed_user(authorization="", x_user_id="erin", x_user_groups="operators", antara_session=session)
    assert user == UserContext(user_id="alice", groups=["employees"])
    with pytest.raises(HTTPException) as error:
        claimed_user(authorization="", x_user_id="erin", x_user_groups="operators", antara_session="")
    assert error.value.status_code == 401


def test_expired_or_forged_sessions_are_refused(password_mode) -> None:
    import jwt

    from api.auth import issue_session

    expired = issue_session(UserContext(user_id="alice", groups=["employees"]), now=datetime(2020, 1, 1, tzinfo=UTC))
    forged = jwt.encode({"sub": "erin", "groups": ["operators"], "exp": 4102444800}, "x" * 32, algorithm="HS256")
    for session in (expired, forged, "garbage"):
        with pytest.raises(HTTPException) as error:
            claimed_user(authorization="", x_user_id="", x_user_groups="", antara_session=session)
        assert error.value.status_code == 401


def test_the_service_token_lets_trusted_scripts_name_a_user(password_mode) -> None:
    user = claimed_user(authorization="Bearer " + "t" * 32, x_user_id="seed", x_user_groups="employees,operators")
    assert user == UserContext(user_id="seed", groups=["employees", "operators"])
    for header in ("Bearer wrong", "Basic " + "t" * 32):
        with pytest.raises(HTTPException) as error:
            claimed_user(authorization=header, x_user_id="seed", x_user_groups="operators")
        assert error.value.status_code == 401


def test_the_service_token_is_refused_without_a_user_or_when_unset(password_mode, monkeypatch) -> None:
    with pytest.raises(HTTPException):
        claimed_user(authorization="Bearer " + "t" * 32, x_user_id="", x_user_groups="")
    monkeypatch.setattr(password_mode, "service_token", "")
    with pytest.raises(HTTPException):
        claimed_user(authorization="Bearer ", x_user_id="seed", x_user_groups="operators")


def test_service_headers_add_the_token_only_when_one_is_set(password_mode, monkeypatch) -> None:
    from api.auth import service_headers

    assert service_headers("flood", "employees") == {
        "X-User-Id": "flood",
        "X-User-Groups": "employees",
        "Authorization": "Bearer " + "t" * 32,
    }
    monkeypatch.setattr(password_mode, "service_token", "")
    assert service_headers("flood", "employees") == {"X-User-Id": "flood", "X-User-Groups": "employees"}


def test_tool_access_lets_operators_in_and_sends_others_to_sign_in(password_mode, monkeypatch) -> None:
    from api.auth import issue_session, tool_access

    erin = issue_session(UserContext(user_id="erin", groups=["operators"]))
    alice = issue_session(UserContext(user_id="alice", groups=["employees"]))
    assert tool_access("operators", erin) == 204
    assert tool_access("operators", alice) == 403
    assert tool_access("operators", "") == 302
    assert tool_access("operators", "garbage") == 302
    monkeypatch.setattr(password_mode, "auth_mode", "headers")
    assert tool_access("operators", "") == 204


async def test_the_directory_is_built_once_and_cached(monkeypatch) -> None:
    from api import auth
    from api.directory.postgres import CachedDirectory

    async def fake_pool() -> object:
        return object()

    monkeypatch.setattr(auth, "pool", fake_pool)
    monkeypatch.setattr(auth, "_directory", [])
    first = await auth.directory_lookup()
    assert isinstance(first, CachedDirectory)
    assert await auth.directory_lookup() is first
