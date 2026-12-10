from fastapi import APIRouter, Depends, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from api.auth import current_user
from api.catalog.router import temporal
from api.mcp import services
from api.mcp.operations import McpOperations
from common.db import pool
from common.models import UserContext

router = APIRouter()
PARSE_ERROR = -32700


async def operations(request: Request) -> McpOperations:
    return McpOperations(await pool(), temporal(request))


@router.post("/mcp")
async def mcp(
    request: Request, user: UserContext = Depends(current_user), ops: McpOperations = Depends(operations)
) -> Response:
    try:
        message = await request.json()
    except ValueError:
        error = {"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": "Parse error"}}
        return JSONResponse(error, status_code=400)
    reply = await services.handle(message, user, ops)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(jsonable_encoder(reply))


@router.get("/mcp")
async def mcp_stream() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
