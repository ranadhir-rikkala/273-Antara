from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from api.access.operations import AccessOperations
from api.access.router import operations
from api.auth import current_user
from api.lifecycle.router import operations as lifecycle_operations
from api.mcp import services
from common.models import LifecycleAsk, UserContext

router = APIRouter()
PARSE_ERROR = -32700


class McpOperations:
    def __init__(self, access: AccessOperations, request: Request) -> None:
        self._access = access
        self._request = request

    def __getattr__(self, name: str) -> Any:
        return getattr(self._access, name)

    async def lifecycle_preview(self, actor: UserContext, ask: LifecycleAsk) -> dict[str, Any]:
        return await (await lifecycle_operations(self._request)).preview(actor, ask)

    async def lifecycle_start(self, actor: UserContext, ask: LifecycleAsk) -> dict[str, Any]:
        return await (await lifecycle_operations(self._request)).start(actor, ask)


@router.post("/mcp")
async def mcp(
    request: Request, user: UserContext = Depends(current_user), ops: AccessOperations = Depends(operations)
) -> Response:
    try:
        message = await request.json()
    except ValueError:
        error = {"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": "Parse error"}}
        return JSONResponse(error, status_code=400)
    reply = await services.handle(message, user, McpOperations(ops, request))
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(jsonable_encoder(reply))


@router.get("/mcp")
async def mcp_stream() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
