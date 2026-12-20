"""04 负责签发文件凭证和读取进度，事件写入统一交给执行服务。"""
from sqlalchemy import select

from backend.app.core.wiring import get_executions, transaction
from backend.app.integrations.access import issue
from backend.app.models import ExecutionLog
from backend.app.services.tasks import owned_task

PUBLIC = {
    "order_id", "plan_id", "agent_id", "subtask_id", "parent_execution_id", "execution_id",
    "artifact_id", "file_id", "round", "attempt", "version", "kind", "progress",
    "duration_ms", "error_code", "failure_tx_id", "tx_id", "escrow_tx_id", "settlement_tx_id",
    "refund_reason", "refund_tx_id", "total_amount", "review_id", "status", "sha256",
}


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


def ingest(event, key):
    receipt = get_executions().apply_event(event, key)
    if "input_files" in receipt:
        return {**receipt, "file_token": issue("child", event.execution_id)}
    return receipt
