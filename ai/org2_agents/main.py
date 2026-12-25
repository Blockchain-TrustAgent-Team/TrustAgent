import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from ai.org2_agents.service import Rejected, Service, digest, public_job
from ai.org2_agents.sales import json_bytes
from ai.org2_agents.store import Capacity, Conflict, Store
from ai.org2_agents.transport import Pending, Transport
from shared.config import ROOT
from shared.agent_bindings import auto_bindings
from shared.service import create_service

ID = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]


class Evaluate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: ID
    subtask_id: ID
    required_capability: str = Field(max_length=64)
    input_format: str = Field(max_length=16)
    description: str = Field(max_length=10000)


class Execute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: ID
    plan_id: ID
    order_id: ID
    subtask_id: ID
    execution_id: ID
    parent_execution_id: ID
    input_files: list[ID] = Field(min_length=1, max_length=1)
    requirements: list[Annotated[str, Field(max_length=2000)]] = Field(max_length=100)
    round: Annotated[int, Field(strict=True, ge=1, le=2)]
    attempt: Annotated[int, Field(strict=True, ge=1, le=2)]
    file_token: SecretStr | None = Field(default=None, exclude=True, max_length=4096)


def create_app(service=None, caller_token=None):
    application = create_service("org2-agents")
    application.state.service = service
    application.state.caller_token = caller_token

    @asynccontextmanager
    async def lifespan(app):
        if app.state.service is None:
            directory = Path(os.getenv("ORG2_STORAGE_DIR", str(ROOT / "storage" / "org2")))
            app.state.service = Service(Store(directory / "executions.sqlite3"), Transport())
        async def recover():
            while True:
                if app.state.service.bindings_ready:
                    for execution_id in app.state.service.store.unfinished():
                        await run_in_threadpool(app.state.service.run, execution_id)
                await asyncio.sleep(15)

        async with auto_bindings(app.state.service):
            task = asyncio.create_task(recover())
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    application.router.lifespan_context = lifespan

    def response(request, data, status=200, message="success", code=0):
        return JSONResponse({"code": code, "message": message, "data": data,
                             "request_id": request.state.request_id}, status_code=status)

    @application.exception_handler(HTTPException)
    async def http_error(request, exc):
        return response(request, None, exc.status_code, str(exc.detail), 3001)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return response(request, None, 422, "请求字段或类型不符合 Org2 接口规范", 3002)

    def authorized(request: Request, authorization: str = Header(default="")):
        token = application.state.caller_token
        if token is None:
            token = os.getenv("ORG2_CALLER_TOKEN", "")
        if not token:
            raise HTTPException(503, "未配置 Org2 调度调用凭证")
        if not hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "服务认证失败")
        if not request.app.state.service.bindings_ready:
            raise HTTPException(503, "等待平台登记目录同步")
        return request.app.state.service

    def agent(service, agent_id):
        if agent_id not in service.agents:
            raise HTTPException(404, "智能体不存在")
        return service.agents[agent_id]

    def snapshot(service, value):
        status = "BUSY" if service.store.unfinished() else "AVAILABLE"
        return {**value, "status": status}

    def key(value):
        if not value or len(value) > 128 or any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise HTTPException(400, "写请求必须提供有效 Idempotency-Key（1 至 128 个可打印 ASCII 字符）")

    router = APIRouter(prefix="/api/v1")

    @router.get("/agents")
    def agents(request: Request, service=Depends(authorized)):
        return response(request, {"items": [snapshot(service, a) for a in service.agents.values()], "next_cursor": None})

    @router.get("/agents/{agent_id}")
    def get_agent(agent_id: str, request: Request, service=Depends(authorized)):
        return response(request, snapshot(service, agent(service, agent_id)))

    @router.post("/agents/{agent_id}/evaluate")
    def evaluate(agent_id: str, body: Evaluate, request: Request,
                 idempotency_key: str = Header(default=""), service=Depends(authorized)):
        key(idempotency_key)
        agent(service, agent_id)
        def calculate():
            a = snapshot(service, service.agents[agent_id])
            reason = None
            if body.required_capability not in a["capabilities"]:
                reason = "能力不匹配"
            elif body.input_format.lower() not in {"csv", "xlsx"}:
                reason = "只支持 csv、xlsx 格式"
            elif a["status"] != "AVAILABLE":
                reason = "服务忙碌"
            return {"agent_id": agent_id, "subtask_id": body.subtask_id,
                    "accepted": reason is None, "quoted_price": a["price"] if reason is None else 0, "reason": reason or ""}
        try:
            result = service.store.evaluation(idempotency_key,
                digest(json_bytes({"agent_id": agent_id, **body.model_dump()})), calculate)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return response(request, result)

    @router.post("/agents/{agent_id}/execute")
    def execute(agent_id: str, body: Execute, request: Request, background: BackgroundTasks,
                idempotency_key: str = Header(default=""), service=Depends(authorized)):
        key(idempotency_key)
        agent(service, agent_id)
        if body.execution_id == body.parent_execution_id:
            raise HTTPException(422, "子执行和根执行 ID 必须不同")
        try:
            job, _ = service.accept(agent_id, body.model_dump(), idempotency_key)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except Rejected as exc:
            raise HTTPException(422, str(exc)) from exc
        except Pending as exc:
            raise HTTPException(503, str(exc)) from exc
        except Capacity as exc:
            raise HTTPException(503, str(exc)) from exc
        if job["status"] in {"PENDING", "RUNNING"}:
            background.add_task(service.run, job["execution_id"], body.file_token.get_secret_value() if body.file_token else None)
        return response(request, public_job(job), 202 if job["status"] in {"PENDING", "RUNNING"} else 200)

    @router.get("/executions/{execution_id}")
    def execution(execution_id: str, request: Request, background: BackgroundTasks, service=Depends(authorized)):
        job = service.store.get(execution_id)
        if job is None:
            raise HTTPException(404, "执行不存在")
        if job["status"] in {"PENDING", "RUNNING"}:
            background.add_task(service.run, execution_id)
        return response(request, public_job(job))

    application.include_router(router)
    return application


app = create_app()
