from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json, digest, new_id
from backend.app.models import (
    BlockchainTransaction,
    Agent,
    Order,
    OrderItem,
    Subtask,
    TaskPlan,
)
from backend.app.repositories.common import as_dict


class OrdersRepository:
    def __init__(self, session: Session):
        self.session = session

    def occupied(self, task_id: str) -> bool:
        query = select(Order.order_id).where(
            Order.task_id == task_id, Order.status != "INVALID"
        )
        return self.session.scalar(query) is not None

    def assignments(self, plan_id: str) -> dict[str, Json]:
        query = (
            select(Subtask).where(Subtask.plan_id == plan_id).with_for_update(read=True)
        )
        return {s.subtask_id: as_dict(s) for s in self.session.scalars(query)}

    def accept(self, user_id: str, key: str, locked: Json) -> None:
        # 与下架共用智能体行锁；锁内确认目录状态，避免预检查后的并发变化。
        agent_ids = sorted({p["agent_id"] for p in locked["items"]})
        for aid in agent_ids:
            agent = self.session.get(Agent, aid, with_for_update=True)
            pending = self.session.scalar(select(BlockchainTransaction.id).where(
                BlockchainTransaction.business_id == aid, BlockchainTransaction.tx_type == "RetireAgent",
                BlockchainTransaction.status.in_(("PENDING", "UNKNOWN"))).limit(1))
            if not agent or agent.status == "RETIRED" or pending:
                raise Error(409, "服务已下架或正在下架，请重新规划", 3002)
        order_id = locked["order_id"]
        self.session.execute(
            update(TaskPlan)
            .where(TaskPlan.plan_id == locked["plan_id"])
            .values(status="CONFIRMED")
        )
        self.session.add(
            Order(
                order_id=order_id,
                task_id=locked["task_id"],
                user_id=user_id,
                plan_id=locked["plan_id"],
                total_amount=locked["total_amount"],
                escrow_amount=0,
                status="CONFIRMING",
            )
        )
        self.session.flush()
        for part in locked["items"]:
            self.session.add(
                OrderItem(
                    item_id=new_id("ITM"),
                    order_id=order_id,
                    subtask_id=part["subtask_id"],
                    agent_id=part["agent_id"],
                    org_id=part["org_id"],
                    locked_price=part["price"],
                )
            )
        self.session.add(
            BlockchainTransaction(
                id=new_id("BTX"),
                business_id=order_id,
                tx_type="CreateOrderAndEscrow",
                request_id=new_id("REQ"),
                request_hash=digest(locked),
                status="PENDING",
                payload={"snapshot": locked, "actor_id": user_id, "key": key},
            )
        )

    def get(self, order_id: str) -> Json | None:
        tx = BlockchainTransaction
        row = self.session.execute(
            select(Order, tx.status, tx.payload)
            .join(tx, tx.business_id == Order.order_id)
            .where(Order.order_id == order_id, tx.tx_type == "CreateOrderAndEscrow")
        ).one_or_none()
        if row is None:
            return None
        order, validation, payload = row
        return {
            **payload["snapshot"],
            **as_dict(order),
            "validation_status": validation,
        }
