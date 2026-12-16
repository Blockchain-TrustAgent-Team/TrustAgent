from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.domain.plans import MAX_POINTS, snapshot
from backend.app.services.plans import PlanRepository
from backend.app.services.ports import Requests
from backend.app.services.quotes import check_offers
from backend.app.services.tasks import TaskRepository, owned_task


class Availability(Protocol):
    def verify(self, items: list[Json]) -> bool:
        """04 核对实时服务状态、归属和价格。无法查询时抛出 Error(503, ...)。"""
        ...


class OrderStore(Protocol):
    def get(self, order_id: str) -> Json | None: ...
    def occupied(self, task_id: str) -> bool: ...
    def assignments(self, plan_id: str) -> dict[str, Json]: ...
    def accept(self, user_id: str, key: str, locked: Json) -> None: ...


class OrdersUnit(Protocol):
    orders: OrderStore
    tasks: TaskRepository
    plans: PlanRepository
    requests: Requests


def _current(task: Json, plan: Json | None, command: Json) -> Json:
    if (
        task["status"] != "QUOTED"
        or not plan
        or plan["status"] != "QUOTED"
        or plan["task_revision"] != task["revision"]
        or any(plan[k] != command[k] for k in ("plan_id", "plan_hash", "total_amount"))
    ):
        raise Error(409, "报价已失效或确认参数与报价不符")
    content = plan["plan_content"]
    if any(
        content[k] != task[k] for k in ("input_files", "requirements", "description")
    ):
        raise Error(409, "需求或输入文件已变化")
    locked = snapshot(task, plan["plan_id"], content["subtasks"])
    if (
        locked["plan_hash"] != plan["plan_hash"]
        or locked["total_amount"] != plan["total_amount"]
    ):
        raise Error(409, "报价快照不一致")
    return locked


def _check_lines(u: OrdersUnit, plan: Json) -> None:
    parts = plan["plan_content"]["subtasks"]
    agents = u.plans.agents({p["agent_id"] for p in parts})
    check_offers(parts, agents)
    lines = u.orders.assignments(plan["plan_id"])
    if len(lines) != len(parts):
        raise Error(409, "方案明细数量不符")
    for part in parts:
        row = lines.get(part["subtask_id"])
        if (
            not row
            or not part["accepted"]
            or row["status"] != "ACCEPTED"
            or row["quoted_price"] != part["price"]
            or any(
                row[k] != part[k] for k in ("agent_id", "capability", "dependencies")
            )
        ):
            raise Error(409, "子任务分工或价格不符")


class Orders:
    def __init__(
        self,
        uow: Callable[[], AbstractContextManager[OrdersUnit]],
        availability: Availability | None = None,
    ):
        self.uow = uow
        self.availability = availability

    def confirm(
        self,
        actor: Actor,
        key: str,
        task_id: str,
        plan_id: str,
        plan_hash: str,
        total_amount: int,
    ) -> Json:
        if type(total_amount) is not int or not 0 <= total_amount <= MAX_POINTS:
            raise Error(422, "无效积分金额")
        command = {
            "task_id": task_id,
            "plan_id": plan_id,
            "plan_hash": plan_hash,
            "total_amount": total_amount,
        }
        scope = (actor.user_id, "task.confirm", key)
        fingerprint = digest(command)
        with self.uow() as u:
            task = owned_task(u.tasks, actor, task_id)
            plan = u.plans.latest(task_id)
            replay = u.requests.replay(*scope, fingerprint)
            if replay is not None:
                return replay
            quote = _current(task, plan, command)

        # 等待外部复核时已释放数据库连接。合约仍须最终核价。
        try:
            if not self.availability:
                raise Error(503, "尚未接入服务状态与报价复核", 3003)
            if self.availability.verify(quote["items"]) is not True:
                raise Error(409, "服务状态或报价已变化，请重新规划", 3002)
        except (Error, TimeoutError) as exc:
            # 慢请求复核失败时，同键竞争者可能已经受理成功。
            with self.uow() as u:
                owned_task(u.tasks, actor, task_id, lock=True)
                replay = u.requests.replay(*scope, fingerprint)
                if replay is not None:
                    return replay
            if isinstance(exc, TimeoutError):
                raise Error(503, "报价复核超时", 3003) from exc
            raise

        order_id = new_id("ORD")
        with self.uow() as u:
            task = owned_task(u.tasks, actor, task_id, lock=True)
            replay = u.requests.claim(*scope, fingerprint, order_id)
            if replay is not None:
                return replay
            plan = u.plans.latest(task_id)
            locked = _current(task, plan, command)
            if u.orders.occupied(task_id):
                raise Error(409, "任务已受理")
            _check_lines(u, plan)
            u.orders.accept(actor.user_id, key, {**locked, "order_id": order_id})
            u.tasks.set_status(task_id, "CONFIRMING")
            receipt = {"task_id": task_id, "order_id": order_id, "status": "CONFIRMING"}
            u.requests.finish(*scope, receipt)
            return receipt

    def get(self, actor: Actor, order_id: str) -> Json:
        actor.require("CLIENT")
        with self.uow() as u:
            order = u.orders.get(order_id)
            if not order:
                raise Error(404, "订单不存在")
            if order["user_id"] != actor.user_id:
                raise Error(403, "无权查看他人的订单", 1003)
            return order
