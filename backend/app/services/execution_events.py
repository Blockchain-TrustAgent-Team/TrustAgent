"""已锁定任务内的子执行状态转换。主动上报和异步回查使用相同的约束。"""

from datetime import datetime

from backend.app.domain.artifacts import KINDS
from backend.app.domain.common import Error, Json
from backend.app.services.execution_ports import ExecutionUnit


def refunded_failure(u: ExecutionUnit, task_id: str, eid: str, payload: Json) -> bool:
    """退款先同步时，仅允许补记触发退款的、已核验的第二次失败。"""
    item = u.executions.get(eid)
    order = u.orders.get(item["order_id"]) if item else None
    tx_id = payload.get("failure_tx_id")
    return bool(item and item["parent_execution_id"] and item["attempt"] == 2 and order
                and order["task_id"] == task_id and order["status"] == "REFUNDED"
                and order.get("refund_reason") == "EXECUTION_FAILED"
                and tx_id and order.get("refund_tx_id") == tx_id
                and u.executions.verified_failure(eid, tx_id))


def terminal_receipt(u: ExecutionUnit, task_id: str, eid: str, kind: str, payload: Json) -> Json | None:
    """回查已确认终态时，迟到事件只引用同一逻辑终态日志。"""
    item = u.executions.get(eid)
    status = {"AGENT_COMPLETED": "COMPLETED", "AGENT_FAILED": "FAILED"}[kind]
    if not item or item["status"] != status:
        return None
    order = u.orders.get(item["order_id"])
    if not order or order["task_id"] != task_id or not item["parent_execution_id"]:
        raise Error(409, "终态事件不属于该任务的子执行", 3002)
    for field in ("subtask_id", "parent_execution_id", "agent_id", "round", "attempt"):
        if field in payload and payload[field] != item[field]:
            raise Error(409, "补报内容与已确认执行不符", 3002)
    if kind == "AGENT_FAILED" and (
        not payload.get("failure_tx_id")
        or payload["failure_tx_id"] != (item["metrics"] or {}).get("failure_tx_id")
        or not u.executions.verified_failure(eid, payload["failure_tx_id"])
    ):
        raise Error(409, "补报失败交易与已确认记录不符", 3002)
    record = u.executions.terminal_log(eid, kind)
    if not record:
        raise Error(409, "缺少已确认的终态记录", 3002)
    return {"seq": record["seq"]}


def _inputs(
    u: ExecutionUnit, task: Json, root: Json, sub: Json, payload: Json
) -> list[str]:
    inputs = []
    if not sub["dependencies"]:
        inputs = task["input_file_ids"]
    for dep in sub["dependencies"]:
        dependency = u.executions.subtask(dep)
        if not dependency or dependency["status"] != "COMPLETED":
            raise Error(409, "前置任务尚未完成", 3002)
        files = u.executions.dependency_files(root["order_id"], root["round"], dep)
        if not files:
            raise Error(409, "缺少前置成果", 3002)
        inputs.extend(files)
    if sub["capability"] == "report":
        change = u.executions.report_change_log(root["order_id"], root["round"], sub["plan_id"])
        if change and change not in inputs:
            inputs.append(change)
    if "input_files" not in payload:
        return inputs
    requested = payload["input_files"]
    if (
        not isinstance(requested, list)
        or not requested
        or any(not isinstance(fid, str) or fid not in inputs for fid in requested)
    ):
        raise Error(403, "输入文件超出分工范围", 7003)
    return requested


def start_child(u: ExecutionUnit, task: Json, eid: str, p: Json, at: datetime) -> None:
    repo = u.executions
    if not p.get("parent_execution_id") or not p.get("subtask_id"):
        raise Error(409, "请提供根执行和子任务编号", 3002)
    root = repo.get(p["parent_execution_id"])
    if not root or root["parent_execution_id"] or root["status"] != "RUNNING":
        raise Error(409, "根执行未登记或已结束", 3002)
    order = u.orders.get(root["order_id"])
    sub = repo.subtask(p["subtask_id"])
    if (
        not order
        or order["task_id"] != task["task_id"]
        or order["status"] != ("ESCROWED" if root["round"] == 1 else "REVISING")
        or not sub
        or sub["plan_id"] != order["plan_id"]
        or not sub["agent_id"]
        or p.get("agent_id") != sub["agent_id"]
        or p.get("round") != root["round"]
        or p.get("attempt") not in (1, 2)
        or repo.get(eid)
    ):
        raise Error(409, "子执行与订单、轮次或分工不符", 3002)
    sid = sub["subtask_id"]
    first = repo.first_attempt(root["execution_id"], sid)
    if p["attempt"] == 1 and first:
        raise Error(409, "已登记该子任务的首次执行", 3002)
    if p["attempt"] == 2 and (
        not first
        or first["status"] != "FAILED"
        or not (first["metrics"] or {}).get("failure_tx_id")
    ):
        raise Error(409, "首次失败未核验", 3002)
    if root["round"] == 2 and sid not in (root["metrics"] or {}).get("rebuild", []):
        raise Error(409, "子任务不在重做范围", 3002)
    inputs = _inputs(u, task, root, sub, p)
    repo.add(
        execution_id=eid,
        order_id=order["order_id"],
        parent_execution_id=root["execution_id"],
        subtask_id=sid,
        agent_id=sub["agent_id"],
        round=root["round"],
        attempt=p["attempt"],
        status="RUNNING",
        started_at=at,
        metrics={"inputs": inputs},
    )
    repo.set_subtask(sid, "RUNNING")


def apply_update(
    u: ExecutionUnit, task_id: str, eid: str, kind: str, payload: Json, at: datetime
) -> Json:
    repo = u.executions
    item = repo.get(eid)
    order = u.orders.get(item["order_id"]) if item else None
    if not order or order["task_id"] != task_id or item["status"] != "RUNNING":
        raise Error(409, "执行编号无效或执行已结束", 3002)
    parent = item["parent_execution_id"]
    if kind == "EXECUTION_STARTED" and parent is None:
        return {}
    if not parent or kind not in {"AGENT_PROGRESS", "AGENT_COMPLETED", "AGENT_FAILED"}:
        raise Error(409, "事件类型与执行层级不匹配", 3002)
    for field in ("subtask_id", "parent_execution_id", "agent_id", "round", "attempt"):
        if field in payload and payload[field] != item[field]:
            raise Error(409, "上报内容与执行记录不符", 3002)
    metrics = dict(item["metrics"] or {})
    if kind == "AGENT_PROGRESS":
        progress = payload.get("progress")
        if (
            type(progress) is not int
            or not metrics.get("progress", 0) <= progress <= 100
        ):
            raise Error(409, "进度无效或倒退", 3002)
        repo.change(eid, metrics={**metrics, "progress": progress})
        return {}

    sid = item["subtask_id"]
    if kind == "AGENT_COMPLETED":
        sub = repo.subtask(sid)
        actual = repo.artifact_kinds(eid)
        if not actual or actual != KINDS.get(sub["capability"]):
            raise Error(409, "缺少必交成果", 3002)
        status = "COMPLETED"
        metrics["progress"] = 100
    else:
        tx_id = payload.get("failure_tx_id")
        if (
            not isinstance(tx_id, str)
            or not tx_id
            or not repo.verified_failure(eid, tx_id)
        ):
            raise Error(409, "失败交易待核验", 3002)
        status = "FAILED"
        metrics["failure_tx_id"] = tx_id

    elapsed = payload.get("duration_ms")
    if type(elapsed) is int and elapsed >= 0:
        metrics["duration_ms"] = elapsed
    repo.change(eid, status=status, ended_at=at, metrics=metrics)
    repo.set_subtask(sid, status)
    if status == "FAILED" and item["attempt"] == 2:
        repo.change(parent, status=status, ended_at=at)
    elif status == "COMPLETED":
        statuses = u.plans.statuses(order["plan_id"])
        if statuses and all(s == "COMPLETED" for s in statuses.values()):
            repo.change(parent, status=status, ended_at=at)
    return {name: item[name] for name in ("subtask_id", "round", "attempt")}
