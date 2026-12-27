"""执行登记和回执处理。所有网络调用由适配层在事务结束后进行。"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.audit import audit
from backend.app.services.decorators import Scope, idempotent, transactional
from backend.app.services.execution_events import apply_update, terminal_receipt, start_child, refunded_failure
from backend.app.services.execution_ports import ExecutionEvent, ExecutionUnit
from backend.app.services.progress import view
from backend.app.services.results import escrow_snapshot
from backend.app.services.tasks import owned_task


def _check_escrow(state: Json, number: int) -> None:
    order, tx = state["order"], state["tx"]
    phase = "ESCROWED" if number == 1 else "REVISING"
    if (
        order["status"] != phase
        or tx["status"] != "VALID"
        or not tx["tx_id"]
        or tx["tx_id"] != order["escrow_tx_id"]
    ):
        raise Error(409, "订单尚未获准执行")


def _rebuild(items: list[Json], ids: list[str]) -> set[str]:
    selected = set(ids)
    if not selected or not selected <= {item["subtask_id"] for item in items}:
        raise Error(409, "重做分工无效")
    while True:
        expanded = selected | {
            item["subtask_id"]
            for item in items
            if selected.intersection(item["dependencies"])
        }
        if expanded == selected:
            return selected
        selected = expanded


class ExecutionService:
    def __init__(self, uow: Callable[[], AbstractContextManager[ExecutionUnit]]):
        self.uow = uow

    @audit("execution.register")
    @transactional
    def register_execution(
        self,
        u: ExecutionUnit,
        order_id: str,
        *,
        review_id: str | None = None,
        subtask_ids: list[str] | None = None,
        reason: str | None = None,
    ) -> Json:
        """同一订单每轮只登记一次，保存原始派发请求供重启恢复。"""
        state = u.results.lock(order_id)
        order = state["order"]
        locked = escrow_snapshot(state)
        number = 2 if review_id is not None else 1
        _check_escrow(state, number)
        metrics = {}
        snapshot = {}
        if number == 2:
            prior = u.executions.root(order_id, 1)
            review = u.executions.review(review_id)
            if (
                not review
                or review["order_id"] != order_id
                or review["round"] != 1
                or review["status"] != "REJECTED"
                or not prior
                or not subtask_ids
            ):
                raise Error(409, "重做请求无效")
            rebuild = _rebuild(locked["items"], subtask_ids)
            metrics = {
                "rebuild": sorted(rebuild),
                "request_hash": digest(
                    {
                        "review_id": review_id,
                        "subtask_ids": sorted(subtask_ids),
                        "reason": reason,
                    }
                ),
            }
            snapshot = {"prior_execution_id": prior["execution_id"]}
        elif subtask_ids is not None or reason is not None:
            raise Error(422, "首轮执行不能指定重做参数")

        root = u.executions.root(order_id, number)
        if root:
            existing = root["metrics"] or {}
            if number == 2 and (
                existing.get("rebuild") != metrics["rebuild"]
                or existing.get("request_hash", metrics["request_hash"])
                != metrics["request_hash"]
            ):
                raise Error(409, "本轮已登记其他重做请求")
            return {
                "execution_id": root["execution_id"],
                "status": root["status"],
                "dispatch": False,
            }

        if state["task_status"] != order["status"]:
            raise Error(409, "任务不在待执行状态")
        if number == 1:
            plan = u.plans.latest(order["task_id"])
            if (
                not plan
                or plan["plan_id"] != order["plan_id"]
                or plan["status"] != "CONFIRMED"
            ):
                raise Error(409, "锁定方案已变更")
            snapshot = {
                **locked,
                "escrow_tx_id": order["escrow_tx_id"],
                "plan": plan["plan_content"],
                "input_files": u.tasks.get(order["task_id"])["input_files"],
            }
        else:
            u.executions.reset(order["plan_id"], rebuild)
        eid = new_id("EXE")
        if number == 1:
            body = {k: snapshot[k] for k in ("task_id", "order_id", "plan_id", "escrow_tx_id", "input_files")}
            fields = ("task_id", "plan_id", "task_revision", "plan_hash", "total_amount")
            body.update(execution_id=eid, round=1,
                        plan={**{k: v for k, v in snapshot["plan"].items() if k != "acceptance"}, **{k: snapshot[k] for k in fields}})
            path = "/executions"
        else:
            path = "/executions/" + snapshot["prior_execution_id"] + "/revise"
            body = dict(execution_id=eid, review_id=review_id, subtask_ids=subtask_ids, reason=reason, round=2)
        metrics["dispatch_request"] = dict(path=path, body=body)
        u.executions.add(
            execution_id=eid,
            order_id=order_id,
            status="PENDING",
            round=number,
            attempt=1,
            metrics=metrics,
        )
        return {
            "execution_id": eid,
            "status": "PENDING",
            "dispatch": True,
            "snapshot": snapshot,
        }

    @audit("execution.acknowledge")
    @transactional
    def acknowledge_execution(self, u: ExecutionUnit, execution_id: str) -> Json:
        """回执和重启回查共用。已受理或已结束的根执行不重新启动。"""
        state = u.results.lock(u.executions.order_id(execution_id))
        root = u.executions.get(execution_id)
        if not root or root["parent_execution_id"] is not None:
            raise Error(409, "只能确认根执行")
        status = root["status"]
        if status == "PENDING":
            _check_escrow(state, root["round"])
            if state["task_status"] != state["order"]["status"]:
                raise Error(409, "执行受理时任务状态已变化")
            status = "RUNNING"
            metrics = dict(root.get("metrics") or {})
            metrics.pop("revision_wait", None)
            u.executions.change(
                execution_id, status=status, started_at=datetime.now(UTC), metrics=metrics
            )
            u.tasks.set_status(state["order"]["task_id"], status)
        return {"execution_id": execution_id, "status": status}

    @audit("execution.log")
    @transactional
    def append_log(
        self,
        u: ExecutionUnit,
        task_id: str,
        event_type: str,
        payload: Json,
        *,
        execution_id: str | None = None,
        event_id: str | None = None,
        at: datetime | None = None,
    ) -> Json:
        """独立的内部日志。已有业务事务的调用方直接使用当前工作单元。"""
        repo = u.executions
        repo.lock_task(task_id)
        if at is not None and at.utcoffset() is None:
            raise Error(422, "事件时间必须包含时区")
        if execution_id is not None:
            order = u.orders.get(repo.order_id(execution_id))
            if not order or order["task_id"] != task_id:
                raise Error(409, "执行不属于该任务", 3002)
        return repo.append_log(
            task_id,
            event_type,
            payload,
            execution_id=execution_id,
            event_id=event_id,
            at=at,
        )

    @audit("execution.event")
    @transactional
    def apply_event(self, u: ExecutionUnit, event: ExecutionEvent, key: str) -> Json:
        """按原幂等键和全局事件编号去重。回执仅保存编号和序号。"""
        task = u.executions.lock_task(event.task_id)
        fingerprint = digest(event.model_dump(mode="json"))
        scope = Scope("orchestrator", "event.ingest", key)

        @idempotent(u.requests, scope, fingerprint, event.event_id)
        @idempotent(u.requests, Scope("orchestrator", "event.identity", event.event_id), fingerprint, event.event_id)
        def apply() -> Json:
            existing = u.executions.log(event.event_id)
            if existing:
                if (
                    existing["task_id"] != event.task_id
                    or (existing["payload"] or {}).get("_hash") != fingerprint
                ):
                    raise Error(409, "事件编号已用于不同内容", 3002)
                return {"event_id": event.event_id, "seq": existing["seq"]}

            at = event.occurred_at.astimezone(UTC)
            kind, eid, payload = event.event_type, event.execution_id, event.payload
            if kind in ("AGENT_COMPLETED", "AGENT_FAILED") and eid:
                saved = terminal_receipt(u, event.task_id, eid, kind, payload)
                if saved:
                    return {"event_id": event.event_id, **saved}
            extra = {}
            if kind in ("TASK_PLANNING", "AGENT_ACCEPTED"):
                plan = u.plans.latest(event.task_id)
                if (
                    task["status"] != "PLANNING"
                    or eid
                    or not plan
                    or plan["plan_id"] != payload.get("plan_id")
                ):
                    raise Error(409, "规划已过期", 3002)
            else:
                late_failure = (kind == "AGENT_FAILED" and eid and task["status"] == "REFUNDED"
                                and refunded_failure(u, event.task_id, eid, payload))
                if (task["status"] != "RUNNING" and not late_failure) or not eid:
                    raise Error(409, "任务尚未启动或已结束", 3002)
                if kind == "AGENT_STARTED":
                    start_child(u, task, eid, payload, at)
                else:
                    extra = apply_update(u, event.task_id, eid, kind, payload, at)
            allowed = {
                "plan_id",
                "agent_id",
                "subtask_id",
                "parent_execution_id",
                "round",
                "attempt",
                "duration_ms",
                "progress",
            }
            if kind == "AGENT_FAILED":
                allowed.update(("failure_tx_id", "error_code"))
            visible = {
                k: v
                for k, v in payload.items()
                if k in allowed and type(v) in (int, str)
            }
            return u.executions.append_log(
                event.task_id,
                kind,
                {**visible, **extra, "_hash": fingerprint},
                execution_id=eid,
                event_id=event.event_id,
                at=at,
            )

        receipt = apply()
        # 重放时根据当前状态重新检查授权，已经结束的执行不能重新获得输入文件。
        if event.event_type == "AGENT_STARTED" and task["status"] == "RUNNING":
            child = u.executions.get(event.execution_id)
            if child and child["status"] == "RUNNING":
                return {**receipt, "input_files": child["metrics"]["inputs"]}
        return receipt

    @audit("execution.recover")
    @transactional
    def recover_terminal(
        self, u: ExecutionUnit, task_id: str, execution_id: str, payload: Json
    ) -> Json | None:
        """仅在异步回查证实终态后调用。与主动上报串行，避免重复计数。"""
        task = u.executions.lock_task(task_id)
        item = u.executions.get(execution_id)
        late_failure = (task["status"] == "REFUNDED" and payload.get("status") == "FAILED"
                        and refunded_failure(u, task_id, execution_id, payload))
        if not item or (task["status"] != "RUNNING" and not late_failure) or item["status"] != "RUNNING":
            return None
        kind = {"COMPLETED": "AGENT_COMPLETED", "FAILED": "AGENT_FAILED"}.get(
            payload.get("status")
        )
        if not kind:
            raise Error(422, "回查尚未确认执行终态")
        at = datetime.now(UTC)
        extra = apply_update(u, task_id, execution_id, kind, payload, at)
        visible = {
            k: payload[k]
            for k in ("status", "duration_ms", "failure_tx_id")
            if k in payload
        }
        return u.executions.append_log(
            task_id, kind, {**visible, **extra}, execution_id=execution_id, at=at
        )

    @transactional
    def details(self, u: ExecutionUnit, actor: Actor, execution_id: str) -> Json:
        order_id = u.executions.order_id(execution_id)
        order = u.orders.get(order_id)
        if not order:
            raise Error(404, "订单不存在")
        owned_task(u.tasks, actor, order["task_id"])
        items = []
        for row in u.executions.details(execution_id):
            item = {
                field: row[field]
                for field in (
                    "execution_id",
                    "subtask_id",
                    "agent_id",
                    "status",
                    "round",
                    "attempt",
                    "started_at",
                    "ended_at",
                )
            }
            metrics = row["metrics"]
            item["metrics"] = (
                {k: v for k, v in metrics.items() if k not in ("request_hash", "dispatch_request")}
                if metrics is not None
                else None
            )
            items.append(item)
        return {"order_id": order_id, "task_id": order["task_id"], "items": items}

    @transactional
    def logs(
        self, u: ExecutionUnit, actor: Actor, task_id: str, after_seq: int, limit: int
    ) -> Json:
        owned_task(u.tasks, actor, task_id)
        rows = u.executions.logs(task_id, after_seq, limit + 1)
        return {
            "items": [view(row) for row in rows[:limit]],
            "next_cursor": str(rows[limit - 1]["seq"]) if len(rows) > limit else None,
        }
