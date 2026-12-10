import hmac
import uuid
from collections.abc import Awaitable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse

from agent.postgres import PostgresAuditLog
from api.lifecycle.operations import LifecycleOperations
from api.lifecycle.services import LifecycleError
from api.scim import services
from api.scim.postgres import PostgresScimDirectory, PostgresScimGroups
from api.scim.services import ScimError
from common.config import settings
from common.db import pool

router = APIRouter(prefix="/scim/v2")
MEDIA = "application/scim+json"


class Scim:
    def __init__(self, request: Request, db: Any) -> None:
        self.base = f"{str(request.base_url).rstrip('/')}/scim/v2"
        self.store = PostgresScimDirectory(db)
        self.groups = PostgresScimGroups(db)
        self.lifecycle = LifecycleOperations(db, getattr(request.app.state, "temporal", None))
        self.audit = PostgresAuditLog(db)


def authorized(authorization: Annotated[str, Header()] = "") -> None:
    scheme, _, token = authorization.partition(" ")
    expected = settings.scim_token
    if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(token.encode(), expected.encode()):
        raise ScimError(401, "Send the SCIM bearer token; provisioning is off until SCIM_TOKEN is set")


async def context(request: Request, _: None = Depends(authorized)) -> Scim:
    return Scim(request, await pool())


def scim_response(body: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status_code, media_type=MEDIA)


def scim_error(error: ScimError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
    return JSONResponse(services.error_body(error), status_code=error.status, media_type=MEDIA, headers=headers)


async def body_of(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as error:
        raise ScimError(400, "The body is not JSON", "invalidSyntax") from error
    if not isinstance(body, dict):
        raise ScimError(400, "The body must be a JSON object", "invalidSyntax")
    return body


async def answered(work: Awaitable[Any], status_code: int = 200) -> JSONResponse:
    try:
        return scim_response(await work, status_code)
    except LifecycleError as error:
        raise ScimError(503, f"Saved, but the lifecycle could not start: {error}") from error


@router.get("/ServiceProviderConfig")
async def provider_config(scim: Scim = Depends(context)) -> JSONResponse:
    return scim_response(services.service_provider_config(scim.base))


@router.get("/ResourceTypes")
async def resource_types(scim: Scim = Depends(context)) -> JSONResponse:
    return scim_response(services.resource_types(scim.base))


@router.get("/Schemas")
async def schemas(scim: Scim = Depends(context)) -> JSONResponse:
    return scim_response(services.schemas(scim.base))


@router.get("/Users")
async def list_users(
    scim: Scim = Depends(context), filter: str | None = None, startIndex: int | None = None, count: int | None = None
) -> JSONResponse:
    return scim_response(await services.list_users(filter, startIndex, count, scim.store, scim.groups, scim.base))


@router.post("/Users")
async def create_user(request: Request, scim: Scim = Depends(context)) -> JSONResponse:
    body = await body_of(request)
    template = settings.lifecycle_principal_template
    work = services.create_user(body, scim.store, scim.groups, scim.lifecycle, scim.audit, template, scim.base)
    return await answered(work, 201)


@router.get("/Users/{user_id}")
async def get_user(user_id: str, scim: Scim = Depends(context)) -> JSONResponse:
    return scim_response(await services.get_user(user_id, scim.store, scim.groups, scim.base))


@router.put("/Users/{user_id}")
async def replace_user(user_id: str, request: Request, scim: Scim = Depends(context)) -> JSONResponse:
    body, template = await body_of(request), settings.lifecycle_principal_template
    return await answered(
        services.replace_user(user_id, body, scim.store, scim.groups, scim.lifecycle, scim.audit, template, scim.base)
    )


@router.patch("/Users/{user_id}")
async def update_user(user_id: str, request: Request, scim: Scim = Depends(context)) -> JSONResponse:
    body, template = await body_of(request), settings.lifecycle_principal_template
    return await answered(
        services.update_user(user_id, body, scim.store, scim.groups, scim.lifecycle, scim.audit, template, scim.base)
    )


@router.delete("/Users/{user_id}", status_code=204)
async def delete_user(user_id: str, scim: Scim = Depends(context)) -> Response:
    try:
        await services.delete_user(user_id, scim.store, scim.lifecycle, scim.audit)
    except LifecycleError as error:
        raise ScimError(503, f"Deleted, but the leaver could not start: {error}") from error
    return Response(status_code=204)


@router.get("/Groups")
async def list_groups(
    scim: Scim = Depends(context),
    filter: str | None = None,
    startIndex: int | None = None,
    count: int | None = None,
    excludedAttributes: str = "",
) -> JSONResponse:
    members = "members" not in excludedAttributes.lower()
    return scim_response(
        await services.list_groups(filter, startIndex, count, scim.store, scim.groups, scim.base, members)
    )


@router.post("/Groups")
async def create_group(request: Request, scim: Scim = Depends(context)) -> JSONResponse:
    body = await body_of(request)
    work = services.create_group(
        body,
        scim.store,
        scim.groups,
        scim.lifecycle,
        scim.audit,
        settings.scim_group_roles,
        str(uuid.uuid4()),
        scim.base,
    )
    return await answered(work, 201)


@router.get("/Groups/{group_id}")
async def get_group(group_id: str, scim: Scim = Depends(context)) -> JSONResponse:
    return scim_response(await services.get_group(group_id, scim.store, scim.groups, scim.base))


@router.put("/Groups/{group_id}")
async def replace_group(group_id: str, request: Request, scim: Scim = Depends(context)) -> JSONResponse:
    body = await body_of(request)
    return await answered(
        services.replace_group(group_id, body, scim.store, scim.groups, scim.lifecycle, scim.audit, scim.base)
    )


@router.patch("/Groups/{group_id}")
async def update_group(group_id: str, request: Request, scim: Scim = Depends(context)) -> JSONResponse:
    body = await body_of(request)
    return await answered(
        services.update_group(group_id, body, scim.store, scim.groups, scim.lifecycle, scim.audit, scim.base)
    )


@router.delete("/Groups/{group_id}", status_code=204)
async def delete_group(group_id: str, scim: Scim = Depends(context)) -> Response:
    await services.delete_group(group_id, scim.groups, scim.audit)
    return Response(status_code=204)
