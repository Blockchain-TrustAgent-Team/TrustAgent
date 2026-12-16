from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json
from backend.app.models import BlockchainTransaction, Order, Task, TaskPlan
from backend.app.repositories.common import as_dict


class ResultsRepository:
    def __init__(self, session: Session):
        self.session = session

    def pending(self, after: str | None, limit: int) -> list[str]:
        query = select(Order.order_id).where(Order.status == "CONFIRMING")
        if after:
            query = query.where(Order.order_id > after)
        return list(self.session.scalars(query.order_by(Order.order_id).limit(limit)))

    def lock(self, order_id: str) -> Json:
        # 先锁任务，再读订单和交易。与任务编辑和按任务分配事件序号保持锁顺序一致。
        task = self.session.scalar(
            select(Task)
            .join(Order)
            .where(Order.order_id == order_id)
            .with_for_update(of=Task)
        )
        if task is None:
            raise Error(404, "订单不存在")
        order = self.session.get(Order, order_id, with_for_update=True)
        tx = self.session.scalars(
            select(BlockchainTransaction)
            .where(
                BlockchainTransaction.business_id == order_id,
                BlockchainTransaction.tx_type == "CreateOrderAndEscrow",
            )
            .with_for_update()
        ).one()
        plan = self.session.get(TaskPlan, order.plan_id)
        return {
            "order": as_dict(order),
            "task_status": task.status,
            "plan_hash": plan.plan_hash,
            "tx": as_dict(tx),
        }

    def mark_dispatched(self, intent_id: str) -> None:
        self.session.execute(
            update(BlockchainTransaction)
            .where(BlockchainTransaction.id == intent_id)
            .values(dispatched_at=func.now())
        )
