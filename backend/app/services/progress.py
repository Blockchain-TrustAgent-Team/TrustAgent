"""事件以任务为锁粒度。数据库是补查和 WebSocket 的同一来源。"""
from datetime import UTC, datetime

from sqlalchemy import func, select

from backend.app.core.wiring import transaction
from backend.app.domain.common import Error, digest, new_id
from backend.app.integrations.access import issue
from backend.app.integrations.storage import KINDS
from backend.app.models import (
    Artifact, BlockchainTransaction, Execution, ExecutionLog, Order, Subtask, Task,
)
from backend.app.services.tasks import owned_task

PUBLIC = {
    "order_id", "plan_id", "agent_id", "subtask_id", "parent_execution_id", "execution_id",
    "artifact_id", "file_id", "round", "attempt", "version", "kind", "progress",
    "duration_ms", "error_code", "failure_tx_id", "tx_id", "escrow_tx_id", "settlement_tx_id",
    "refund_reason", "refund_tx_id", "total_amount", "review_id", "status", "sha256",
}


def conflict(message):
    raise Error(409, message, 3002)


def emit(db, task_id, event_type, payload, *, execution_id=None, event_id=None, at=None):
    # 所有调用方已在同一事务锁定 Task。与 03 的 ResultsRepository.event 共用序列。
    seq = db.scalar(select(func.coalesce(func.max(ExecutionLog.seq), 0) + 1)
                    .where(ExecutionLog.task_id == task_id))
    row = ExecutionLog(task_id=task_id, event_id=event_id or new_id("EVT"),
                       execution_id=execution_id, seq=seq, event_type=event_type,
                       occurred_at=at or datetime.now(UTC), message=event_type, payload=payload)
    db.add(row)
    db.flush()
    return row


def view(row):
    visible = {k: v for k, v in (row.payload or {}).items()
               if k in PUBLIC and isinstance(v, (str, int, float)) and len(str(v)) <= 256}
    return dict(event_id=row.event_id, task_id=row.task_id, execution_id=row.execution_id,
                seq=row.seq, event_type=row.event_type, occurred_at=row.occurred_at,
                message=row.event_type, payload=visible)


def logs(actor, task_id, after_seq=0, limit=50):
    with transaction() as u:
        owned_task(u.tasks, actor, task_id)
        rows = u.session.scalars(
            select(ExecutionLog).where(ExecutionLog.task_id == task_id, ExecutionLog.seq > after_seq)
            .order_by(ExecutionLog.seq).limit(limit + 1)
        ).all()
        return dict(items=[view(r) for r in rows[:limit]],
                    next_cursor=str(rows[limit - 1].seq) if len(rows) > limit else None)


def _start(db, task, eid, p, at):
    if not p.get("parent_execution_id") or not p.get("subtask_id"):
        conflict("请提供根执行和子任务编号")
    root = db.get(Execution, p.get("parent_execution_id"))
    if not root or root.parent_execution_id or root.status != "RUNNING":
        conflict("根执行未登记或已结束")
    order = db.get(Order, root.order_id)
    sub = db.get(Subtask, p.get("subtask_id"))
    if (not sub or order.task_id != task.task_id or sub.plan_id != order.plan_id
            or not sub.agent_id or p.get("agent_id") != sub.agent_id
            or p.get("round") != root.round or order.status != ("ESCROWED" if root.round == 1 else "REVISING")
            or p.get("attempt") not in (1, 2) or db.get(Execution, eid)):
        conflict("子执行与订单、轮次或分工不符")
    if p["attempt"] == 2:
        first = db.scalar(select(Execution).filter_by(parent_execution_id=root.execution_id,
                                                     subtask_id=sub.subtask_id, attempt=1))
        if not first or first.status != "FAILED" or not (first.metrics or {}).get("failure_tx_id"):
            conflict("首次失败未核验")
    if root.round == 2 and sub.subtask_id not in (root.metrics or {}).get("rebuild", []):
        conflict("子任务不在重做范围")
    if not sub.dependencies:
        inputs = task.input_file_ids
    else:
        inputs = []
        for dep in sub.dependencies:
            if db.get(Subtask, dep).status != "COMPLETED":
                conflict("前置任务尚未完成")
            before = db.scalar(select(Execution).where(
                Execution.order_id == order.order_id, Execution.subtask_id == dep,
                Execution.round <= root.round
            ).order_by(Execution.round.desc(), Execution.attempt.desc()).limit(1))
            if not before or before.status != "COMPLETED":
                conflict("前置任务尚未完成")
            files = db.scalars(select(Artifact.file_id).filter_by(
                execution_id=before.execution_id).order_by(Artifact.kind)).all()
            if not files:
                conflict("缺少前置成果")
            inputs.extend(files)
    if sub.capability == "report":
        cleaner = db.scalar(select(Subtask).filter_by(plan_id=order.plan_id, capability="data_cleaning"))
        if cleaner:
            if cleaner.status != "COMPLETED":
                conflict("清洗尚未完成")
            change = db.scalar(select(Artifact.file_id).join(Execution, Execution.execution_id == Artifact.execution_id)
                              .where(Execution.order_id == order.order_id, Execution.subtask_id == cleaner.subtask_id,
                                     Execution.status == "COMPLETED", Execution.round <= root.round,
                                     Artifact.kind == "change_log")
                              .order_by(Execution.round.desc(), Execution.attempt.desc(), Artifact.version.desc()).limit(1))
            if not change:
                conflict("缺少清洗变更记录")
            inputs.append(change)
    if "input_files" in p:
        requested = p["input_files"]
        if (not isinstance(requested, list) or not requested
                or any(not isinstance(f, str) or f not in inputs for f in requested)):
            raise Error(403, "输入文件超出分工范围", 7003)
        inputs = requested
    db.add(Execution(execution_id=eid, order_id=order.order_id,
                     parent_execution_id=root.execution_id, subtask_id=sub.subtask_id,
                     agent_id=sub.agent_id, round=root.round, attempt=p["attempt"],
                     status="RUNNING", started_at=at, metrics={"inputs": inputs}))
    sub.status = "RUNNING"
    db.flush()


def update_execution(db, task, eid, kind, p, at):
    item = db.get(Execution, eid)
    if not item or db.get(Order, item.order_id).task_id != task.task_id or item.status != "RUNNING":
        conflict("执行编号无效或执行已结束")
    if kind == "EXECUTION_STARTED":
        if item.parent_execution_id is not None:
            conflict("执行层级错误")
        return
    if not item.parent_execution_id:
        conflict("缺少子执行")
    for field in ("subtask_id", "parent_execution_id", "agent_id", "round", "attempt"):
        if field in p and p[field] != getattr(item, field):
            conflict("上报内容与执行记录不符")
    sub = db.get(Subtask, item.subtask_id)
    metrics = dict(item.metrics or {})
    if kind == "AGENT_PROGRESS":
        progress = p.get("progress")
        if type(progress) is not int or not metrics.get("progress", 0) <= progress <= 100:
            conflict("进度无效或倒退")
        metrics["progress"] = progress
    else:
        if kind == "AGENT_COMPLETED":
            actual = set(db.scalars(select(Artifact.kind).filter_by(execution_id=eid)))
            if not actual or actual != KINDS.get(sub.capability):
                conflict("缺少必交成果")
            item.status = sub.status = "COMPLETED"
            metrics["progress"] = 100
        else:
            # 仅接受已由后端回查并登记的有效失败。超时或未核验时不计次数。
            tx = db.scalar(select(BlockchainTransaction).filter_by(
                business_id=eid, tx_type="RecordFailure", tx_id=p.get("failure_tx_id"), status="VALID"))
            if not tx or not tx.tx_id:
                conflict("失败交易待核验")
            metrics["failure_tx_id"] = tx.tx_id
            item.status = sub.status = "FAILED"
        item.ended_at = at
        if type(p.get("duration_ms")) is int and p["duration_ms"] >= 0:
            metrics["duration_ms"] = p["duration_ms"]
    item.metrics = metrics
    if item.status != "RUNNING":
        # 直接上报和漏报回查都以已登记的执行为准。
        p.update(subtask_id=item.subtask_id, round=item.round, attempt=item.attempt)
        db.flush()
        order = db.get(Order, item.order_id)
        root = db.get(Execution, item.parent_execution_id)
        if item.status == "FAILED" and item.attempt == 2:
            root.status, root.ended_at = "FAILED", at
        elif item.status == "COMPLETED":
            statuses = db.scalars(select(Subtask.status).filter_by(plan_id=order.plan_id)).all()
            if statuses and all(s == "COMPLETED" for s in statuses):
                root.status, root.ended_at = "COMPLETED", at


def ingest(event, key):
    task_id, eid, kind = event.task_id, event.execution_id, event.event_type
    at, p = event.occurred_at.astimezone(UTC), dict(event.payload)
    fingerprint = digest(event.model_dump(mode="json"))
    with transaction() as u:
        db = u.session
        task = db.get(Task, task_id, with_for_update=True)
        if not task:
            raise Error(404, "任务不存在")
        scope = ("orchestrator", "event.ingest", key)
        saved = u.requests.claim(*scope, fingerprint, event.event_id)
        row = db.get(ExecutionLog, event.event_id)
        if row:
            if (row.payload or {}).get("_hash") != fingerprint:
                conflict("事件编号已用于不同内容")
        else:
            if kind in ("TASK_PLANNING", "AGENT_ACCEPTED"):
                if task.status != "PLANNING" or eid or (u.plans.latest(task_id) or {}).get("plan_id") != p.get("plan_id") or not p.get("plan_id"):
                    conflict("规划已过期")
            else:
                if task.status != "RUNNING" or not eid:
                    conflict("任务尚未启动或已结束")
                if kind == "AGENT_STARTED":
                    _start(db, task, eid, p, at)
                else:
                    update_execution(db, task, eid, kind, p, at)
            allowed = {"plan_id", "agent_id", "subtask_id", "parent_execution_id",
                       "round", "attempt", "duration_ms", "progress"}
            if kind == "AGENT_FAILED":
                allowed.update(("failure_tx_id", "error_code"))
            payload = {k: v for k, v in p.items() if k in allowed and type(v) in (int, str)}
            row = emit(db, task_id, kind, dict(payload, _hash=fingerprint),
                       execution_id=eid, event_id=event.event_id, at=at)
        receipt = {"event_id": row.event_id, "seq": row.seq}
        if not saved:
            u.requests.finish(*scope, receipt)
        if kind == "AGENT_STARTED":
            child = db.get(Execution, eid)
            if child.status == "RUNNING" and task.status == "RUNNING":
                receipt = dict(receipt, file_token=issue("child", eid), input_files=child.metrics["inputs"])
        return receipt
