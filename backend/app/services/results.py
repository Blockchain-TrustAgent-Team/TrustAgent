"""仅供 01 编排和 04 回查使用，不暴露在 HTTP 路由中。"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from backend.app.domain.common import Error, Json, digest


class ResultRepository(Protocol):
    def pending(self, after: str | None, limit: int) -> list[str]: ...
    def lock(self, order_id: str) -> Json: ...
    def mark_dispatched(self, intent_id: str) -> None: ...


class ResultsUnit(Protocol):
    results: ResultRepository


def _snapshot(state: Json) -> Json:
    order, tx = state["order"], state["tx"]
    payload = tx["payload"]
    snapshot = payload["snapshot"]
    if (
        digest(snapshot) != tx["request_hash"]
        or payload["actor_id"] != order["user_id"]
        or snapshot["plan_hash"] != state["plan_hash"]
        or any(
            snapshot[k] != order[k]
            for k in ("order_id", "task_id", "plan_id", "total_amount")
        )
    ):
        raise Error(409, "托管意图与订单不一致", 5001)
    return snapshot


class Results:
    def __init__(self, uow: Callable[[], AbstractContextManager[ResultsUnit]]):
        self.uow = uow

    def pending(self, after: str | None = None, limit: int = 100) -> list[str]:
        """按订单号分页扫描未决意图，每轮回查从头开始。"""
        if not 1 <= limit <= 1000:
            raise Error(422, "批次大小无效")
        with self.uow() as u:
            return u.results.pending(after, limit)

    def claim(self, order_id: str) -> Json | None:
        """提交事务后仅 DISPATCH 允许首次发送。进程中断或响应丢失时只回查。"""
        with self.uow() as u:
            state = u.results.lock(order_id)
            if state["order"]["status"] != "CONFIRMING":
                return None
            if state["task_status"] != "CONFIRMING":
                raise Error(409, "任务未处于确认中")
            _snapshot(state)
            tx = state["tx"]
            dispatch = (
                not tx["dispatched_at"]
                and not tx["tx_id"]
                and tx["status"] == "PENDING"
            )
            if dispatch:
                u.results.mark_dispatched(tx["id"])
            return {
                **tx["payload"],
                "action": "DISPATCH" if dispatch else "LOOKUP",
                "tx_id": tx["tx_id"],
                "request_id": tx["request_id"],
            }
