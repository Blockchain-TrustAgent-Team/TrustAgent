from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json, digest, new_id
from backend.app.models import (
    BlockchainTransaction,
    Execution,
    ExecutionLog,
    Order,
    PointTransaction,
    Review,
    ReviewVote,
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

    def record(
        self, order_id: str, tx_id: str, block: int | None, tx_type: str, payload: Json
    ) -> None:
        # 末票可能已经登记。保留原始索引和请求，按交易号补记相应业务动作与流水。
        added = self.session.scalar(
            insert(BlockchainTransaction)
            .values(
                id=new_id("BTX"),
                business_id=order_id,
                tx_id=tx_id,
                tx_type=tx_type,
                status="VALID",
                block_number=block,
                request_id=new_id("REQ"),
                request_hash=digest(payload),
                payload=payload,
            )
            .on_conflict_do_nothing(index_elements=["tx_id"])
            .returning(BlockchainTransaction.id)
        )
        if added:
            return
        existing = self.session.scalar(
            select(BlockchainTransaction)
            .where(BlockchainTransaction.tx_id == tx_id)
            .with_for_update()
        )
        if (
            existing.tx_type != tx_type
            or existing.status == "INVALID"
            or (block is not None and existing.block_number not in (None, block))
            or not self._belongs(existing, order_id)
        ):
            raise Error(409, "交易类型、归属或状态不符", 5001)
        existing.status = "VALID"
        if block is not None:
            existing.block_number = block

    def _belongs(self, tx: BlockchainTransaction, order_id: str) -> bool:
        if tx.business_id == order_id:
            return True
        if tx.tx_type == "RecordFailure":
            execution = self.session.get(Execution, tx.business_id)
            return execution is not None and execution.order_id == order_id
        if tx.tx_type == "SubmitVote":
            return bool(
                self.session.scalar(
                    select(Review.review_id)
                    .outerjoin(ReviewVote)
                    .where(
                        Review.order_id == order_id,
                        (Review.review_id == tx.business_id)
                        | (
                            (ReviewVote.vote_id == tx.business_id)
                            & (ReviewVote.tx_id == tx.tx_id)
                        ),
                    )
                )
            )
        return False
