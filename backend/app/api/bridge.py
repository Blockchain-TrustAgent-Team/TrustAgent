"""04 文件、执行、进度及查询接口。"""
import asyncio
import hashlib
import json
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, Field
from starlette.concurrency import run_in_threadpool

from backend.app.api import ledger
from backend.app.api.common import (
    Body, CurrentActor, IdempotencyKey, Limit, PolicyRouter, require_roles, success,
)
from backend.app.core.wiring import get_auth, get_executions, transaction
from backend.app.domain.common import Error, digest
from backend.app.domain.idempotency import IDEMPOTENCY_KEY_PATTERN
from backend.app.integrations import access, ai, chain, remote, storage
from backend.app.models import Artifact, ExecutionLog, File, Order, Review
from backend.app.services import delivery
from backend.app.services.executions import ExecutionService
from backend.app.services.tasks import owned_task
from sqlalchemy import select

router = APIRouter()
users = PolicyRouter()
UseExecutions = Annotated[ExecutionService, Depends(get_executions)]
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]
Identifier = Annotated[str, Field(pattern="^[A-Za-z0-9_-]{1,64}$")]


def identity(bearer: Bearer):
    if not bearer or bearer.scheme.lower() != "bearer":
        raise Error(401, "需要登录或提供文件凭证", 1001)
    token = bearer.credentials
    if token.startswith("file1."):
        return access.parse(token)
    return get_auth().authenticate(token)


FileActor = Annotated[object, Depends(identity)]
# 仅文件上传暂时兼容 09 的旧成果键，实际授权和表单还须与键逐项匹配。
UploadKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        max_length=128,
        pattern=IDEMPOTENCY_KEY_PATTERN + r"|^[A-Za-z0-9_-]{1,64}:upload:(cleaned_table|change_log|analysis)$",
    ),
]


async def form_data(request, allowed):
    size = request.headers.get("content-length", "")
    if (not size.isascii() or not size.isdigit() or len(size) > 10
            or int(size) > storage.MAX_BYTES + 65536):
        raise Error(413, "请提供 Content-Length，文件不能超过 16 MiB", 7001)
    if request.headers.get("content-type", "").split(";")[0].strip() != "multipart/form-data":
        raise Error(422, "需要 multipart/form-data", 7001)
    async with request.form(max_files=1, max_fields=6, max_part_size=4096) as form:
        if len(form.multi_items()) != len(form) or set(form) - allowed - {"file"}:
            raise Error(422, "上传字段重复或未知", 7001)
        file = form.get("file")
        if not getattr(file, "filename", None):
            raise Error(422, "缺少文件", 7001)
        data = await file.read(storage.MAX_BYTES + 1)
        if not data or len(data) > storage.MAX_BYTES:
            raise Error(422, "文件为空或过大", 7001)
        fields = {k: form[k] for k in allowed if k in form}
        if "version" in fields:
            v = fields["version"]
            if not v.isascii() or not v.isdigit() or len(v) > 9 or int(v) < 1:
                raise Error(422, "成果版本无效", 7001)
            fields["version"] = int(v)
        return file.filename, data, fields


def multipart(*names):
    props = {"file": {"type": "string", "format": "binary"}}
    props.update({n: {"type": "integer" if n == "version" else "string"} for n in names})
    return {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["file"], "properties": props}}}}}


@router.post("/files", status_code=201,
             openapi_extra=multipart("task_id", "execution_id", "version", "kind", "artifact_id"))
async def upload(request: Request, actor: FileActor, key: UploadKey):
    name, data, fields = await form_data(request, {"task_id", "execution_id", "version", "kind", "artifact_id"})
    if ":" in key and (
        not isinstance(actor, access.Grant)
        or actor.scope != "child"
        or actor.resource != fields.get("execution_id")
        or key != f"{actor.resource}:upload:{fields.get('kind')}"
    ):
        raise Error(422, "上传幂等键与文件凭证或成果不符", 9002)
    result = await run_in_threadpool(delivery.upload, actor, key, name, data, **fields)
    return success(result, request)


@router.get("/files/{file_id}")
def metadata(request: Request, file_id: str, actor: FileActor):
    return success(delivery.fetch(actor, file_id)[0], request)


@router.get("/files/{file_id}/download")
def download(file_id: str, actor: FileActor):
    info, data = delivery.fetch(actor, file_id, download=True)
    return Response(data, media_type=info["mime_type"], headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(info["filename"], safe=""),
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@users.get("/tasks/{task_id}/artifacts")
def artifacts(request: Request, actor: CurrentActor, task_id: str, cursor: str | None = None,
              limit: Limit = 50):
    return success(delivery.list_artifacts(task_id, actor, cursor, limit), request)


def verify_file(actor, data, fields, key):
    with transaction() as u:
        if set(fields) != {"artifact_id", "version"}:
            raise Error(422, "需要成果编号和版本")
        art = u.session.scalar(select(Artifact).filter_by(**fields))
        if not art:
            raise Error(404, "成果不存在")
        if actor.role == "SUPERVISOR":
            delivery.authorize(u.session, actor, u.session.get(File, art.file_id))
        else:
            owned_task(u.tasks, actor, art.task_id)
        sha = hashlib.sha256(data).hexdigest()
        scope = (actor.user_id, "evidence.verify", key)
        fingerprint = digest(dict(fields, sha256=sha))
        existing = u.requests.replay(*scope, fingerprint)
        if existing:
            return existing
    evidence = chain.verify_delivery(**fields)
    result = dict(**fields, sha256=sha, evidence_sha256=evidence["sha256"],
                  matched=sha == evidence["sha256"], tx_id=evidence["tx_id"])
    with transaction() as u:
        existing = u.requests.claim(*scope, fingerprint, fields["artifact_id"])
        if existing:
            return existing
        u.requests.finish(*scope, result)
    return result


@users.post("/evidence/verify", openapi_extra=multipart("artifact_id", "version"))
async def verify(request: Request, actor: CurrentActor, key: IdempotencyKey):
    _, data, fields = await form_data(request, {"artifact_id", "version"})
    return success(await run_in_threadpool(verify_file, actor, data, fields, key), request)


class Event(Body):
    event_id: Identifier
    task_id: Identifier
    execution_id: Identifier | None = None
    event_type: Literal["TASK_PLANNING", "AGENT_ACCEPTED", "EXECUTION_STARTED",
                        "AGENT_STARTED", "AGENT_PROGRESS", "AGENT_COMPLETED", "AGENT_FAILED"]
    occurred_at: AwareDatetime
    payload: dict = Field(max_length=64)


@router.post("/internal/execution-events")
def execution_event(request: Request, event: Event, key: IdempotencyKey, bearer: Bearer,
                    service: UseExecutions):
    if not bearer:
        raise Error(401, "缺少服务令牌", 1001)
    access.check_sender(bearer.credentials)
    if len(json.dumps(event.payload)) > 65536:
        raise Error(422, "事件内容过大")
    for field in ("parent_execution_id", "subtask_id", "agent_id", "plan_id"):
        if field in event.payload:
            remote.segment(event.payload[field])
    for field in ("attempt", "round"):
        if field in event.payload and type(event.payload[field]) is not int:
            raise Error(422, "事件轮次或尝试次数格式错误")
    if event.event_type == "AGENT_STARTED":
        # 先检查本地签发配置。提交后只向仍在运行的子执行发放文件凭证。
        access.secret("FILE_GRANT_SECRET")
    elif event.event_type == "AGENT_FAILED":
        chain.verify_failure(event)
    receipt = service.apply_event(event, key)
    if "input_files" in receipt:
        receipt = {**receipt, "file_token": access.issue("child", event.execution_id)}
    return success(receipt, request)


def page_offset(cursor: str | None = None) -> int:
    # 前端通用列表首次传 cursor=，后续传上一页的 next_cursor。
    if not cursor:
        return 0
    if not cursor.isascii() or not cursor.isdigit() or len(cursor) > 19 or int(cursor) >= 2**63:
        raise Error(422, "分页游标无效")
    return int(cursor)


PageOffset = Annotated[int, Depends(page_offset)]


@users.get("/tasks/{task_id}/logs")
@require_roles("CLIENT")
def events(request: Request, task_id: str, actor: CurrentActor, service: UseExecutions,
           cursor: PageOffset, after_seq: Annotated[int, Query(ge=0, lt=2**63)] = 0,
           limit: Limit = 50):
    return success(service.logs(actor, task_id, max(after_seq, cursor), limit), request)


@users.get("/tasks/{task_id}/trace")
def trace(request: Request, task_id: str, actor: CurrentActor,
          cursor: PageOffset, limit: Limit = 50):
    with transaction() as u:
        task = owned_task(u.tasks, actor, task_id)
    page = ledger.timeline(task_id, task["order_id"], cursor, limit)
    return success(dict(page, task_id=task_id, order_id=task["order_id"], status=task["status"]), request)


@users.get("/executions/{execution_id}")
@require_roles("CLIENT")
def execution(request: Request, execution_id: str, actor: CurrentActor, service: UseExecutions):
    return success(service.details(actor, execution_id), request)


def stream_page(token, task_id, cursor):
    actor = get_auth().authenticate(token)
    return get_executions().logs(actor, task_id, cursor, 100)["items"]


@router.websocket("/ws/tasks/{task_id}")
async def subscribe(socket: WebSocket, task_id: str, after_seq: int = Query(0, ge=0)):
    await socket.accept()
    try:
        auth = socket.headers.get("authorization", "")
        if not auth:
            auth = await asyncio.wait_for(socket.receive_text(), 8)
        if not auth.startswith("Bearer ") or len(auth) > 8192:
            await socket.close(4401)
            return
        while True:
            rows = await run_in_threadpool(stream_page, auth[7:], task_id, after_seq)
            for row in rows:
                await socket.send_json(jsonable_encoder(row))
                after_seq = row["seq"]
            if len(rows) < 100:
                try:
                    if (await asyncio.wait_for(socket.receive(), 0.8))["type"] == "websocket.disconnect":
                        return
                except asyncio.TimeoutError:
                    pass
    except WebSocketDisconnect:
        return
    except (Error, asyncio.TimeoutError) as exc:
        await socket.close(4403 if isinstance(exc, Error) and exc.status != 401 else 4401)


@users.get("/reviews/{review_id}/ai-report")
def report(request: Request, review_id: str, actor: CurrentActor):
    with transaction() as u:
        db = u.session
        review = db.get(Review, review_id)
        if not review:
            raise Error(404, "验收不存在")
        order = db.get(Order, review.order_id)
        from backend.app.services.review_access import authorize
        authorize(db, actor, review)
        if review.ai_report_file_id:
            file = db.get(File, review.ai_report_file_id)
            rows = db.scalars(select(ExecutionLog).filter_by(task_id=order.task_id, event_type="AI_REVIEW_COMPLETED"))
            tx = next((r.payload["tx_id"] for r in rows if r.payload.get("review_id") == review_id), None)
            if file and tx:
                return success(dict(json.loads(storage.read(file.storage_key, file.sha256)), vote_tx_id=tx), request)
    return success(ai.archive_report(review_id), request)


@users.post('/reviews/{review_id}/ai-retry')
@require_roles('CLIENT')
def retry_ai_review(request: Request, review_id: str, actor: CurrentActor):
    from backend.app.services.review_access import authorize
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, '验收不存在')
        authorize(u.session, actor, review)
        order = u.session.get(Order, review.order_id)
        if review.status not in ('OPEN', 'DISPUTED') or order.status != 'REVIEWING':
            raise Error(409, '仅可重试仍在验收中的 AI 评审')
    remote.call('AI_REVIEWER', '/reviews/' + remote.segment(review_id) + '/retry', method='POST')
    return success(ai.request_review(review_id), request)


@users.post('/reviews/{review_id}/ai-advice')
@require_roles('CLIENT')
def request_ai_advice(request: Request, review_id: str, actor: CurrentActor):
    from backend.app.services.review_access import authorize
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, '验收不存在')
        authorize(u.session, actor, review)
        order = u.session.get(Order, review.order_id)
        if review.review_policy != 'BUYER_V1' or review.status not in ('OPEN', 'DISPUTED') or order.status != 'REVIEWING':
            raise Error(409, '本轮不允许请求 AI 参考意见')
    return success(ai.request_review(review_id), request)


@users.get("/orders/{order_id}/settlement")
def settlement(request: Request, actor: CurrentActor, order_id: str):
    with transaction() as u:
        data = u.orders.get(order_id)
        if not data:
            raise Error(404, "订单不存在")
        owned_task(u.tasks, actor, data["task_id"])
        if data["status"] != "SETTLED":
            return success({k: data[k] for k in ("order_id", "status", "refund_reason", "refund_tx_id")}, request)
    result = remote.call(remote.GATEWAY, "/orders/" + remote.segment(order_id) + "/settlement")
    chain.same(result, {k: data[k] for k in ("order_id", "total_amount", "settlement_tx_id")})
    return success({k: result[k] for k in ("order_id", "total_amount", "distributions",
                                           "status", "settlement_tx_id") if k in result}, request)


router.include_router(users)
router.include_router(ledger.router)
