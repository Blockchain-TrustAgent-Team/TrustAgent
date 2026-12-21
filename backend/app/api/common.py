from collections.abc import Callable
from typing import Annotated, Any, Generic, TypeVar

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

from backend.app.core.wiring import get_auth
from backend.app.domain.common import Actor, Error
from backend.app.domain.idempotency import IDEMPOTENCY_KEY_PATTERN
from backend.app.services.auth import Auth
from shared.schemas.http import Response

IdempotencyKey = Annotated[
    str,
    Header(alias="Idempotency-Key", max_length=128, pattern=IDEMPOTENCY_KEY_PATTERN),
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


def current_actor(
    auth: Annotated[Auth, Depends(get_auth)],
    bearer: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> Actor:
    if bearer is None:
        raise Error(401, "请先登录", 1001)
    return auth.authenticate(bearer.credentials)


CurrentActor = Annotated[Actor, Depends(current_actor)]

T = TypeVar("T")
Limit = Annotated[int, Query(ge=1, le=100)]


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None


def require_role(role: str, *alternatives: str):
    def check(actor: CurrentActor) -> Actor:
        if actor.role not in alternatives:
            actor.require(role)
        return actor

    return check


Provider = Annotated[Actor, Depends(require_role("PROVIDER"))]
Buyer = Annotated[Actor, Depends(require_role("CLIENT"))]


Endpoint = TypeVar("Endpoint", bound=Callable[..., Any])


def _access(roles: tuple[str, ...] | None):
    def annotate(endpoint: Endpoint) -> Endpoint:
        if hasattr(endpoint, "_required_roles"):
            raise ValueError("访问策略只能声明一次，且必须写在路由装饰器下方")
        setattr(endpoint, "_required_roles", roles)
        return endpoint

    return annotate


public = _access(None)


def require_roles(role: str, *alternatives: str):
    """允许任一指定角色。只标记原函数，保留其签名及同步或异步调用方式。"""
    return _access((role, *alternatives))


class PolicyRouter(APIRouter):
    """业务子路由默认要求登录，只有显式 @public 的接口可匿名访问。"""

    def add_api_route(
        self, path: str, endpoint: Callable, *, dependencies=None, **kwargs
    ) -> None:
        # 登记默认策略，避免把权限装饰器误写在路由装饰器外层后静默失效。
        roles = vars(endpoint).setdefault("_required_roles", ())
        if roles is not None:
            guard = require_role(*roles) if roles else current_actor
            # 与参数中的 CurrentActor 共用 FastAPI 的请求级依赖缓存。
            dependencies = [Depends(guard), *(dependencies or ())]
        super().add_api_route(path, endpoint, dependencies=dependencies, **kwargs)
