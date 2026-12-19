"""08 规划调度 HTTP 入口。仅接收已认证后端请求；以单进程运行。"""
import asyncio
import hmac
import os
from datetime import datetime, timezone
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ai.orchestrator.clients import Services
from ai.orchestrator.engine import Engine
from ai.orchestrator.models import ExecuteRequest, PlanRequest, RetryRequest, ReviseRequest
from ai.orchestrator.planner import Planner
from ai.orchestrator.protocol import Error, new_id
from ai.orchestrator.store import Store
from shared.service import create_service

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^\S+$")]


def public_execution(root):
    return {k: v for k, v in root.items() if k not in ("plan", "replaced_outputs")}


def create_app(store=None, services=None, planner=None, token=None, background=True):
    app = create_service("orchestrator")
    services = services or Services()
    planner = planner or Planner(services, os.getenv("ORCHESTRATOR_PLANNER", "rules"))

    def plan_event(plan, event_type, payload, suffix=""):
        identity = plan["plan_id"] + ":" + event_type + suffix
        try:
            app.state.store.get("event", identity)
        except Error:
            app.state.store.put("event", identity, {
                "event_id": new_id("EVT"), "task_id": plan["task_id"], "event_type": event_type,
                "occurred_at": datetime.now(timezone.utc).isoformat(), "payload": payload, "delivered": False})

    async def tick():
        for plan in app.state.store.all("plan"):
            plan_event(plan, "TASK_PLANNING", {"plan_id": plan["plan_id"]})
            if plan["status"] == "PLANNING":
                try:
                    plan = await planner.generate(plan["request"])
                except Error as exc:
                    plan = {**plan["request"], "status": "DRAFT", "subtasks": [], "total_amount": 0,
                            "plan_hash": None, "reason": exc.message}
                except Exception:
                    plan = {**plan["request"], "status": "DRAFT", "subtasks": [], "total_amount": 0,
                            "plan_hash": None, "reason": "规划服务异常，请检查配置或服务响应"}
                app.state.store.put("plan", plan["plan_id"], plan)
            for part in plan.get("subtasks", []):
                if part["accepted"]:
                    plan_event(plan, "AGENT_ACCEPTED", {"plan_id": plan["plan_id"], **part}, part["subtask_id"])
            if plan["status"] == "QUOTED":
                plan_event(plan, "PLAN_CREATED", plan)
        # 规划结果可先查询；后端不可用时把通知留在持久化发件箱重发。
        for event in app.state.store.all("event"):
            if event["delivered"] or "execution_id" in event:
                continue
            try:
                await services.call("backend", "POST", "/internal/execution-events",
                                    {k: v for k, v in event.items() if k != "delivered"}, key=event["event_id"])
            except Error:
                break
            event["delivered"] = True
            # 找回本地记录键，无须要求后端知道本地键。
            suffix = event["payload"].get("subtask_id", "") if event["event_type"] == "AGENT_ACCEPTED" else ""
            identity = event["payload"]["plan_id"] + ":" + event["event_type"] + suffix
            app.state.store.put("event", identity, event)
        for root in app.state.store.all("execution"):
            if root["status"] not in ("PENDING", "RUNNING"):
                continue
            try:
                await app.state.engine.run(root["execution_id"])
            except Exception:
                root = app.state.store.get("execution", root["execution_id"])
                root["waiting_reason"] = "调度异常，已保留原执行编号等待核验"
                app.state.store.put("execution", root["execution_id"], root)

    async def worker():
        while True:
            await tick()
            await asyncio.sleep(2)

    @asynccontextmanager
    async def lifespan(_):
        app.state.store = store or Store(os.getenv("ORCHESTRATOR_STATE_PATH", "runtime/orchestrator/state.sqlite3"))
        app.state.engine = Engine(app.state.store, services)
        task = asyncio.create_task(worker()) if background else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if store is None:
                app.state.store.close()

    app.router.lifespan_context = lifespan
    app.state.tick = tick

    def auth(authorization: Annotated[str | None, Header()] = None):
        expected = token if token is not None else os.getenv("ORCHESTRATOR_SERVICE_TOKEN", "")
        if not expected:
            raise Error(503, "未配置 ORCHESTRATOR_SERVICE_TOKEN", 1001)
        if not authorization or not hmac.compare_digest(authorization.encode(), ("Bearer " + expected).encode()):
            raise Error(401, "服务凭证无效", 1001)

    def response(request, data):
        return dict(code=0, message="success", data=data, request_id=request.state.request_id)

    @app.exception_handler(Error)
    async def failed(request: Request, exc: Error):
        return JSONResponse(dict(code=exc.code, message=exc.message, data=None, request_id=request.state.request_id),
                            status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc):
        return await failed(request, Error(422, "请求字段、类型或边界不符合接口约定"))

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(auth)])

    @router.post("/plans", status_code=202)
    async def plans(body: PlanRequest, request: Request, key: IdempotencyKey):
        initial = {"plan_id": body.plan_id, "task_id": body.task_id, "status": "PLANNING", "request": body.model_dump()}
        result = app.state.store.claim("plan", key, body.model_dump(), "plan", body.plan_id, initial)
        return response(request, {k: v for k, v in result.items() if k != "request"})

    @router.get("/plans/{plan_id}")
    async def plan(plan_id: str, request: Request):
        result = app.state.store.get("plan", plan_id)
        return response(request, {k: v for k, v in result.items() if k != "request"})

    @router.post("/executions", status_code=202)
    async def executions(body: ExecuteRequest, request: Request, key: IdempotencyKey):
        if body.round != 1:
            raise Error(422, "第二轮须通过 revise 创建并核验首轮验收结果")
        existing = [r for r in app.state.store.all("execution") if r["execution_id"] == body.execution_id]
        if not existing:
            await app.state.engine.verify_order(body.model_dump())
        result = app.state.engine.create(body, key)
        return response(request, public_execution(result))

    @router.get("/executions/{execution_id}")
    async def execution(execution_id: str, request: Request):
        return response(request, public_execution(app.state.store.get("execution", execution_id)))

    @router.post("/executions/{execution_id}/retry", status_code=202)
    async def retry(execution_id: str, body: RetryRequest, request: Request, key: IdempotencyKey):
        identity = execution_id + ":" + str(body.round) + ":" + body.subtask_id
        try:
            marker = app.state.store.get("retry", identity)
        except Error:
            marker = None
        if marker is None:
            await app.state.engine.retry(execution_id, body)
        marker = app.state.store.claim("retry:" + execution_id, key, body.model_dump(), "retry", identity, {"execution_id": execution_id})
        return response(request, public_execution(app.state.store.get("execution", marker["execution_id"])))

    @router.post("/executions/{execution_id}/revise", status_code=202)
    async def revise(execution_id: str, body: ReviseRequest, request: Request, key: IdempotencyKey):
        result = await app.state.engine.revise(execution_id, body, key)
        return response(request, public_execution(result))

    app.include_router(router)
    return app


app = create_app()
