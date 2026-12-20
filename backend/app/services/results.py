"""仅供 01 编排和 04 回查使用，不暴露在 HTTP 路由中。"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from backend.app.domain.common import Error, Json, digest
from backend.app.services.audit import audit
from backend.app.services.decorators import transactional


@dataclass(frozen=True)
class VerifiedResult:
    """由 04 依据交易回查和链上业务键组装，禁止从客户端反序列化。"""

    order_id: str
    task_id: str
    plan_hash: str
    total_amount: int
    action: str
    validation_status: str
    tx_id: str | None = None
    block_number: int | None = None
    no_valid_order: bool = False
    distributions: dict[str, int] | None = None
    refund_reason: str | None = None


class ResultRepository(Protocol):
    def pending(self, after: str | None, limit: int) -> list[str]: ...
    def lock(self, order_id: str) -> Json: ...
    def mark_dispatched(self, intent_id: str) -> None: ...

    def observe(
        self, intent_id: str, status: str, tx_id: str | None, block: int | None
    ) -> None: ...
    def transition(
        self, order: Json, task_status: str, *, plan_status: str | None = None, **fields
    ) -> None: ...
    def points(
        self,
        order: Json,
        tx_id: str,
        kind: str,
        amount: int,
        wallet_id: str | None = None,
    ) -> None: ...
    def record(
        self, order_id: str, tx_id: str, block: int | None, tx_type: str, payload: Json
    ) -> None: ...
    def event(self, task_id: str, event_type: str, payload: Json) -> None: ...


class ResultsUnit(Protocol):
    results: ResultRepository


def escrow_snapshot(state: Json) -> Json:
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

    @transactional
    def pending(
        self, u: ResultsUnit, after: str | None = None, limit: int = 100
    ) -> list[str]:
        """按订单号分页扫描未决意图，每轮回查从头开始。"""
        if not 1 <= limit <= 1000:
            raise Error(422, "批次大小无效")
        return u.results.pending(after, limit)

    @audit("order.claim")
    @transactional
    def claim(self, u: ResultsUnit, order_id: str) -> Json | None:
        """提交事务后仅 DISPATCH 允许首次发送。进程中断或响应丢失时只回查。"""
        state = u.results.lock(order_id)
        if state["order"]["status"] != "CONFIRMING":
            return None
        if state["task_status"] != "CONFIRMING":
            raise Error(409, "任务未处于确认中")
        escrow_snapshot(state)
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

    @audit("order.apply")
    @transactional
    def apply(self, u: ResultsUnit, result: VerifiedResult) -> bool:
        """仅首次发生业务状态转换时返回 True。事务退出后由编排方通知订阅者。"""
        if result.validation_status not in {"PENDING", "UNKNOWN", "VALID", "INVALID"}:
            raise Error(422, "交易核验状态无效", 5002)
        if result.validation_status in {"VALID", "INVALID"} and not result.tx_id:
            raise Error(422, "已核验的交易必须有交易号", 5002)
        if result.tx_id is not None and (
            not result.tx_id.strip() or len(result.tx_id) > 128
        ):
            raise Error(422, "交易号无效", 5002)
        if result.block_number is not None and (
            type(result.block_number) is not int or not 0 <= result.block_number < 2**63
        ):
            raise Error(422, "区块编号无效", 5002)
        state = u.results.lock(result.order_id)
        snapshot = escrow_snapshot(state)
        if (
            result.task_id != snapshot["task_id"]
            or result.plan_hash != snapshot["plan_hash"]
            or type(result.total_amount) is not int
            or result.total_amount != snapshot["total_amount"]
        ):
            raise Error(409, "交易与确认快照不符", 5001)
        if result.action == "ESCROW":
            return _escrow(u.results, state, result)
        if result.action == "SETTLE":
            return _settle(u.results, state, result)
        if result.action == "REFUND":
            return _refund(u.results, state, result)
        raise Error(422, "未知交易动作", 5002)


def _escrow(repo: ResultRepository, state: Json, r: VerifiedResult) -> bool:
    order, tx = state["order"], state["tx"]
    status = r.validation_status
    if tx["tx_id"] and r.tx_id and tx["tx_id"] != r.tx_id:
        raise Error(409, "托管交易号不一致", 5001)
    if tx["status"] in {"VALID", "INVALID"}:
        if status in {"PENDING", "UNKNOWN"}:
            return False
        if tx["status"] != status:
            raise Error(409, "托管交易结论冲突", 5001)
    if order["status"] != "CONFIRMING":
        return False
    if state["task_status"] != "CONFIRMING":
        raise Error(409, "任务未处于确认中")
    repo.observe(tx["id"], status, r.tx_id or tx["tx_id"], r.block_number)
    if status == "INVALID" and r.no_valid_order is True:
        repo.transition(order, "PLANNING", plan_status="SUPERSEDED", status="INVALID")
        return True
    if status != "VALID":
        return False
    repo.transition(
        order,
        "ESCROWED",
        status="ESCROWED",
        escrow_tx_id=r.tx_id,
        escrow_amount=r.total_amount,
    )
    repo.points(order, r.tx_id, "ESCROW", r.total_amount)
    repo.event(
        r.task_id,
        "ORDER_ESCROWED",
        {
            "order_id": r.order_id,
            "escrow_tx_id": r.tx_id,
            "total_amount": r.total_amount,
        },
    )
    return True


def _can_finish(state: Json, r: VerifiedResult, tx_field: str) -> bool:
    if r.validation_status != "VALID":
        return False
    order = state["order"]
    if order[tx_field] == r.tx_id:
        return False
    if (
        state["tx"]["status"] != "VALID"
        or order["status"] not in {"ESCROWED", "REVIEWING", "REVISING"}
        or state["task_status"] not in {"ESCROWED", "RUNNING", "REVIEWING", "REVISING"}
        or order["escrow_amount"] != r.total_amount
    ):
        raise Error(409, "订单未托管或已结束", 4002)
    return True


def _settle(repo: ResultRepository, state: Json, r: VerifiedResult) -> bool:
    if not _can_finish(state, r, "settlement_tx_id"):
        return False
    shares: dict[str, int] = {}
    for item in state["tx"]["payload"]["snapshot"]["items"]:
        org = item["org_id"]
        shares[org] = shares.get(org, 0) + item["price"]
    if (
        r.distributions != shares
        or any(type(v) is not int for v in r.distributions.values())
        or sum(shares.values()) != r.total_amount
    ):
        raise Error(409, "分账结果与锁价明细不符", 4002)
    order = state["order"]
    payload = {
        "order_id": r.order_id,
        "settlement_tx_id": r.tx_id,
        "total_amount": r.total_amount,
        "distributions": [
            {"org_id": org, "amount": amount} for org, amount in shares.items()
        ],
    }
    repo.record(r.order_id, r.tx_id, r.block_number, "SubmitVote", payload)
    repo.transition(
        order,
        "COMPLETED",
        status="SETTLED",
        escrow_amount=0,
        settlement_tx_id=r.tx_id,
        settled_at=datetime.now(UTC),
    )
    repo.points(order, r.tx_id, "PAYMENT", r.total_amount)
    for org, amount in shares.items():
        repo.points(order, r.tx_id, "INCOME", amount, org)
    repo.event(r.task_id, "ORDER_SETTLED", payload)
    return True


def _refund(repo: ResultRepository, state: Json, r: VerifiedResult) -> bool:
    if not _can_finish(state, r, "refund_tx_id"):
        return False
    if r.refund_reason not in {"EXECUTION_FAILED", "REVIEW_REJECTED"}:
        raise Error(422, "无效的链上退款原因", 4003)
    order = state["order"]
    tx_type = "RecordFailure" if r.refund_reason == "EXECUTION_FAILED" else "SubmitVote"
    payload = {
        "order_id": r.order_id,
        "refund_tx_id": r.tx_id,
        "total_amount": r.total_amount,
        "refund_reason": r.refund_reason,
    }
    repo.record(r.order_id, r.tx_id, r.block_number, tx_type, payload)
    repo.transition(
        order,
        "REFUNDED",
        status="REFUNDED",
        escrow_amount=0,
        refund_reason=r.refund_reason,
        refund_tx_id=r.tx_id,
    )
    repo.points(order, r.tx_id, "REFUND", r.total_amount)
    repo.event(r.task_id, "ORDER_REFUNDED", payload)
    return True
