from fastapi import APIRouter, Depends
from starlette.requests import HTTPConnection

from backend.app.api import agent_bindings, auth, bridge, catalog, orders, organizations, plans, reviews, tasks, wallet
from backend.app.domain.common import Error


async def reject_duplicate_idempotency_key(connection: HTTPConnection) -> None:
    # 同一路由还挂载 WebSocket。只检查 HTTP 写请求，保留原有的单值格式校验。
    if connection.scope.get("method") not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    # 直接统计原始字段，兼容保留头名大小写的 ASGI 服务器。
    headers = connection.scope.get("headers", ())
    if sum(name.lower() == b"idempotency-key" for name, _ in headers) > 1:
        raise Error(400, "Idempotency-Key 请求头只能出现一次", 4000)


router = APIRouter(
    prefix="/api/v1", dependencies=[Depends(reject_duplicate_idempotency_key)]
)
router.include_router(auth.router)
router.include_router(organizations.router)
router.include_router(catalog.router)
router.include_router(tasks.router)
router.include_router(plans.router)
router.include_router(orders.router)
router.include_router(bridge.router)
router.include_router(reviews.router)
router.include_router(wallet.router)
router.include_router(agent_bindings.router)
