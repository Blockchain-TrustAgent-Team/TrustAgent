from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json, new_id
from backend.app.models import (
    BlockchainTransaction,
    ExecutionLog,
    Order,
    PointTransaction,
    Task,
    TaskPlan,
    User,
)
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

    def observe(
        self, intent_id: str, status: str, tx_id: str | None, block: int | None
    ) -> None:
        tx = self.session.get(BlockchainTransaction, intent_id)
        if tx.dispatched_at is None:
            tx.dispatched_at = func.now()
        tx.status = status
        tx.tx_id = tx_id
        if block is not None:
            tx.block_number = block
        try:
            self.session.flush()
        except IntegrityError as e:
            if getattr(e.orig, "sqlstate", None) == "23505":
                raise Error(409, "交易号已关联其他业务", 5001) from e
            raise

    def transition(
        self, order: Json, task_status: str, *, plan_status: str | None = None, **fields
    ) -> None:
        self.session.get(Task, order["task_id"]).status = task_status
        self.session.execute(
            update(Order).where(Order.order_id == order["order_id"]).values(**fields)
        )
        if plan_status is not None:
            self.session.get(TaskPlan, order["plan_id"]).status = plan_status

    def points(
        self,
        order: Json,
        tx_id: str,
        kind: str,
        amount: int,
        wallet_id: str | None = None,
    ) -> None:
        if wallet_id is None:
            wallet_id = self.session.get(User, order["user_id"]).wallet_id
        if not wallet_id:
            raise Error(409, "缺少积分账户映射", 4001)
        self.session.add(
            PointTransaction(
                id=new_id("PTX"),
                order_id=order["order_id"],
                tx_id=tx_id,
                wallet_id=wallet_id,
                type=kind,
                amount=amount,
            )
        )

    def event(self, task_id: str, event_type: str, payload: Json) -> None:
        # 与 04 约定，所有事件写入方先锁同一任务行。
        seq = self.session.scalar(
            select(func.coalesce(func.max(ExecutionLog.seq), 0) + 1).where(
                ExecutionLog.task_id == task_id
            )
        )
        self.session.add(
            ExecutionLog(
                event_id=new_id("EVT"),
                task_id=task_id,
                seq=seq,
                event_type=event_type,
                occurred_at=func.now(),
                message=event_type,
                payload=payload,
            )
        )
