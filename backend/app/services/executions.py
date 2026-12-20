"""执行登记和回执处理。所有网络调用由适配层在事务结束后进行。"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Protocol

from backend.app.domain.common import Error, Json, digest, new_id
from backend.app.services.audit import audit
from backend.app.services.decorators import transactional
from backend.app.services.orders import OrderStore
from backend.app.services.plans import PlanRepository
from backend.app.services.results import ResultRepository, escrow_snapshot
from backend.app.services.tasks import TaskRepository


class ExecutionStore(Protocol):
    def lock_task(self, task_id: str) -> Json: ...
    def log(self, event_id: str) -> Json | None: ...
    def append_log(
        self,
        task_id: str,
        event_type: str,
        payload: Json,
        *,
        execution_id: str | None = None,
        event_id: str | None = None,
        at: datetime | None = None,
    ) -> Json: ...
    def order_id(self, execution_id: str) -> str: ...
    def root(self, order_id: str, number: int) -> Json | None: ...
    def review(self, review_id: str) -> Json | None: ...
    def reset(self, plan_id: str, subtask_ids: set[str]) -> None: ...
    def add(self, **fields) -> None: ...
    def get(self, execution_id: str) -> Json | None: ...
    def change(self, execution_id: str, **fields) -> None: ...


class ExecutionUnit(Protocol):
    executions: ExecutionStore
    results: ResultRepository
    orders: OrderStore
    tasks: TaskRepository
    plans: PlanRepository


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
        """同一订单每轮只登记一次。重入时返回原编号，禁止重复发送。"""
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
            u.executions.change(
                execution_id, status=status, started_at=datetime.now(UTC)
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
