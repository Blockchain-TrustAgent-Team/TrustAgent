"""从受信任的执行查询恢复漏报。失败仍必须匹配链上记录。"""
from datetime import datetime, UTC
from types import SimpleNamespace

from backend.app.core.wiring import transaction
from backend.app.integrations import ai, chain, remote
from backend.app.models import Agent, Execution, Order, Task
from backend.app.services.progress import emit, update_execution


def recover_execution(eid):
    with transaction() as u:
        db = u.session
        ex = db.get(Execution, eid)
        if not ex or ex.status not in ("PENDING", "RUNNING"):
            return
        order = db.get(Order, ex.order_id)
        task_id = order.task_id
        org = None
        if ex.parent_execution_id:
            org = db.get(Agent, ex.agent_id).org_id
    result = remote.query_execution(eid, org)
    if not org:
        if result.get("status") in ("PENDING", "RUNNING", "COMPLETED"):
            ai.acknowledge(eid)
        return
    if result.get("status") not in ("COMPLETED", "FAILED"):
        return
    failed = result["status"] == "FAILED"
    payload = {"status": result["status"]}
    if failed:
        payload["failure_tx_id"] = result.get("failure_tx_id")
        chain.verify_failure(SimpleNamespace(task_id=task_id, execution_id=eid, payload=payload))
    metrics = result.get("metrics")
    if isinstance(metrics, dict) and type(metrics.get("duration_ms")) is int:
        payload["duration_ms"] = metrics["duration_ms"]
    with transaction() as u:
        db = u.session
        task = db.get(Task, task_id, with_for_update=True)
        ex = db.get(Execution, eid)
        if ex.status != "RUNNING" or task.status != "RUNNING":
            return
        kind = "AGENT_FAILED" if failed else "AGENT_COMPLETED"
        update_execution(db, task, eid, kind, payload, datetime.now(UTC))
        emit(db, task_id, kind, payload, execution_id=eid)
