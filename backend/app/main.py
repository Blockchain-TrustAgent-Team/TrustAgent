import logging
from time import perf_counter

from fastapi import Request

from backend.app.api.common import install_errors
from backend.app.api.router import router
from backend.app.services.audit import logger, request_context, request_id, safe_id
from shared.service import create_service

app = create_service("backend")
app.include_router(router)
install_errors(app)

if not logger.hasHandlers():
    logger.addHandler(logging.StreamHandler())
logger.setLevel(logging.INFO)


@app.middleware("http")
async def measure_request(request: Request, call_next):
    # 共享中间件在内层生成编号，延迟读取同一个 state，避免重复生成。
    state = request.state
    with request_context(lambda: getattr(state, "request_id", None)):
        started = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            logger.info(
                "http route=%s request_id=%s status=%d duration_ms=%.2f",
                safe_id(getattr(route, "name", None)),
                request_id(),
                status,
                (perf_counter() - started) * 1000,
            )
