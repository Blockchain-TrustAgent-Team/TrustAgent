from typing import Annotated

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

from backend.app.domain.common import Error
from shared.schemas.http import Response

IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", max_length=128, pattern=r"^\S+$")
]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


def success(data, request: Request) -> Response:
    return Response(
        code=0, message="success", data=data, request_id=request.state.request_id
    )


def install_errors(app: FastAPI):
    @app.exception_handler(Error)
    async def failure(request: Request, exc: Error):
        body = Response(
            code=exc.code,
            message=exc.message,
            data=None,
            request_id=request.state.request_id,
        )
        return JSONResponse(
            body.model_dump(),
            status_code=exc.status,
            headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        first = exc.errors()[0]
        field = ".".join(map(str, first["loc"]))
        status = 400 if first["type"] == "json_invalid" else 422
        return await failure(request, Error(status, f"请求参数无效 {field}", 9002))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return await failure(request, Error(exc.status_code, str(exc.detail), 9003))
