"""供调度和平台查询的 Org3 服务。"""
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from pydantic import Field

from .api import ID, AuthorizedFiles, application, authorize, key, response
from .data import Strict
from .service import Generator, public

caller = Depends(authorize)


class Evaluate(Strict):
    task_id: ID
    subtask_id: ID
    required_capability: str = Field(min_length=1, max_length=64)
    input_format: str = Field(min_length=1, max_length=16)
    description: str = Field(max_length=8000)


class Execute(AuthorizedFiles):
    plan_id: ID
    subtask_id: ID
    execution_id: ID
    parent_execution_id: ID
    input_files: list[ID] = Field(min_length=1, max_length=4)
    attempt: int = Field(ge=1, le=2)


def create_app(service=None):
    app = application("org3-agents", "ORG3", "ORG3_SERVICE_TOKEN", Generator, service)
    router = APIRouter(prefix="/api/v1")

    @router.get("/agents")
    def agents(request: Request, service=caller, cursor: int = Query(0, ge=0),
               limit: int = Query(50, ge=1, le=100)):
        ids = list(service.agents)
        page = [service.agent(i) for i in ids[cursor:cursor + limit]]
        nxt = cursor + len(page)
        return response(request, {"items": page, "next_cursor": str(nxt) if nxt < len(ids) else None})

    @router.get("/agents/{agent_id}")
    def agent(request: Request, agent_id: ID, service=caller):
        return response(request, service.agent(agent_id))

    @router.post("/agents/{agent_id}/evaluate")
    def evaluate(request: Request, agent_id: ID, body: Evaluate, service=caller):
        agent = service.agent(agent_id)
        reason = None
        if body.required_capability not in agent["capabilities"]:
            reason = "服务能力不匹配"
        elif body.input_format.lower() not in agent["supported_inputs"]:
            reason = "需要 JSON 销售统计"
        elif agent["status"] != "AVAILABLE":
            reason = "服务忙碌" if agent["status"] == "BUSY" else "服务离线，请检查模型或字体配置"
        result = {"agent_id": agent_id, "subtask_id": body.subtask_id, "accepted": reason is None,
                  "quoted_price": agent["price"] if reason is None else 0, "reason": reason or ""}
        return response(request, service.store.offer(key(request), {"agent_id": agent_id, **body.model_dump()}, result))

    @router.post("/agents/{agent_id}/execute", status_code=202)
    def execute(request: Request, agent_id: ID, body: Execute, background: BackgroundTasks,
                service=caller):
        token = body.grant("child", body.execution_id)
        job = service.accept(agent_id, body.model_dump(), key(request))
        pending = job["status"] in {"PENDING", "RUNNING"}
        if pending:
            background.add_task(service.run, job["id"], token)
        return response(request, public(job), 202 if pending else 200)

    @router.get("/executions/{execution_id}")
    def execution(request: Request, execution_id: ID, background: BackgroundTasks, service=caller):
        job = service.store.get(execution_id)
        if job.get("submitted") and job["status"] == "PENDING":
            background.add_task(service.run, execution_id)
        return response(request, public(job))

    app.include_router(router)
    return app


app = create_app()
