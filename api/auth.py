import hmac
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Any

import jwt
from fastapi import Cookie, Depends, Header, HTTPException
from jwt import PyJWKClient

from api.directory.ports import Directory
from api.directory.postgres import CachedDirectory, PostgresDirectory
from api.directory.services import AccountDisabledError, effective_user
from common.config import settings
from common.db import pool
from common.models import UserContext
from common.passwords import verify_password

SESSION_COOKIE = "antara_session"


def groups_from_claims(claims: dict[str, Any]) -> list[str]:
    return sorted({group.strip("/").split("/")[-1] for group in claims.get("groups", []) if group.strip("/")})


@lru_cache(maxsize=1)
def _jwks() -> PyJWKClient:
    url = settings.oidc_jwks_url or f"{settings.oidc_issuer}/protocol/openid-connect/certs"
    return PyJWKClient(url, cache_keys=True)


def verify_token(token: str) -> dict[str, Any]:
    key = _jwks().get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=["RS256"], issuer=settings.oidc_issuer, options={"verify_aud": False})
    if settings.oidc_client_id and claims.get("azp") != settings.oidc_client_id:
        raise jwt.InvalidTokenError("Token was issued to a different client")
    return claims


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def _split_groups(groups: str) -> list[str]:
    return [g.strip() for g in groups.split(",") if g.strip()]


def login(username: str, password: str) -> UserContext | None:
    account = settings.login_users.get(username) if settings.auth_mode == "password" else None
    if not account or not verify_password(password, str(account.get("password", ""))):
        return None
    return UserContext(user_id=username, groups=list(account.get("groups", [])))


def issue_session(user: UserContext, now: datetime | None = None) -> str:
    expires = (now or datetime.now(UTC)) + timedelta(hours=settings.session_hours)
    claims = {"sub": user.user_id, "groups": user.groups, "exp": expires}
    return jwt.encode(claims, settings.session_secret, algorithm="HS256")


def read_session(session: str) -> UserContext:
    try:
        claims = jwt.decode(session, settings.session_secret, algorithms=["HS256"])
    except jwt.PyJWTError as error:
        raise _unauthorized("Sign in again") from error
    return UserContext(user_id=claims["sub"], groups=list(claims.get("groups", [])))


def _is_service_token(authorization: str) -> bool:
    scheme, _, token = authorization.partition(" ")
    expected = settings.service_token
    return scheme.lower() == "bearer" and bool(expected) and hmac.compare_digest(token, expected)


def service_headers(user_id: str, groups: str) -> dict[str, str]:
    headers = {"X-User-Id": user_id, "X-User-Groups": groups}
    if settings.service_token:
        headers["Authorization"] = f"Bearer {settings.service_token}"
    return headers


def tool_access(group: str, session: str) -> int:
    if settings.auth_mode != "password":
        return 204
    try:
        user = read_session(session)
    except HTTPException:
        return 302
    return 204 if group in user.groups else 403


def claimed_user(
    authorization: Annotated[str, Header()] = "",
    x_user_id: Annotated[str, Header()] = "",
    x_user_groups: Annotated[str, Header()] = "",
    antara_session: Annotated[str, Cookie()] = "",
) -> UserContext:
    if settings.auth_mode == "headers":
        if not x_user_id:
            raise _unauthorized("Send X-User-Id and X-User-Groups headers")
        return UserContext(user_id=x_user_id, groups=_split_groups(x_user_groups))
    if settings.auth_mode == "password":
        if authorization:
            if not _is_service_token(authorization) or not x_user_id:
                raise _unauthorized("Invalid service token")
            return UserContext(user_id=x_user_id, groups=_split_groups(x_user_groups))
        if not antara_session:
            raise _unauthorized("Sign in first")
        return read_session(antara_session)
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("Missing bearer token")
    try:
        claims = verify_token(token)
    except (jwt.PyJWTError, jwt.PyJWKClientError) as error:
        raise _unauthorized(f"Invalid token: {error}") from error
    return UserContext(user_id=claims.get("preferred_username") or claims["sub"], groups=groups_from_claims(claims))


_directory: list[Directory] = []


async def directory_lookup() -> Directory:
    if not _directory:
        _directory.append(CachedDirectory(PostgresDirectory(await pool())))
    return _directory[0]


async def current_user(
    claimed: UserContext = Depends(claimed_user), directory: Directory = Depends(directory_lookup)
) -> UserContext:
    try:
        return effective_user(claimed, await directory.get(claimed.user_id))
    except AccountDisabledError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
