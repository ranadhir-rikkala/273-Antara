from fastapi import APIRouter, Depends, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from api.access.operations import AccessOperations
from api.access.router import operations
from api.auth import current_user
from api.mcp import services
from common.models import UserContext

router = APIRouter()
PARSE_ERROR = -32700


@router.post("/mcp")
async def mcp(
    request: Request, user: UserContext = Depends(current_user), ops: AccessOperations = Depends(operations)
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
