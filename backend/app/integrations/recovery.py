"""从受信任的执行查询恢复漏报。失败仍必须匹配链上记录。"""
from datetime import UTC, datetime
from types import SimpleNamespace

from backend.app.core.wiring import get_executions, transaction
from backend.app.domain.common import Error
from backend.app.integrations import ai, chain, remote
from backend.app.models import Agent, Execution, Order


def recover_execution(eid):
    try:
        return _recover_execution(eid)
    except Error as exc:
        # 只记录未受理的返工根执行，不保存上游报文或改变业务状态。
        with transaction() as u:
            ex = u.session.get(Execution, eid, with_for_update=True)
            if ex and ex.round == 2 and not ex.parent_execution_id and ex.status == "PENDING":
                now = datetime.now(UTC).isoformat()
                metrics = ex.metrics or {}
                first = metrics.get("revision_wait", {}).get("since", now)
                code = "CONFLICT" if exc.status == 409 else "UNCONFIRMED"
                ex.metrics = {**metrics, "revision_wait": dict(code=code, since=first, checked_at=now)}
        raise


def _recover_execution(eid):
    with transaction() as u:
        db = u.session
        ex = db.get(Execution, eid)
        if not ex or ex.status not in ("PENDING", "RUNNING"):
            return
        order = db.get(Order, ex.order_id)
        task_id = order.task_id
        status = ex.status
        org = None
        if ex.parent_execution_id:
            org = db.get(Agent, ex.agent_id).org_id
    try:
        result = remote.query_execution(eid, org)
    except Error as exc:
        if org is None and exc.status == 404 and status == "PENDING":
            return ai.dispatch_execution(eid)
        raise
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
    get_executions().recover_terminal(task_id, eid, payload)
