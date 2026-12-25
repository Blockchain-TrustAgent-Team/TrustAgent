from datetime import UTC, datetime

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json, digest
from backend.app.models import (
    Agent,
    Artifact,
    BlockchainTransaction,
    Execution,
    Order,
    OrderItem,
    Organization,
    Subtask,
)
from backend.app.repositories.common import as_dict


class CatalogRepository:
    def __init__(self, session: Session):
        self.session = session

    def _agents(self):
        return (
            select(
                Agent.agent_id,
                Agent.org_id,
                Organization.msp_id.label("owner_msp"),
                Agent.name,
                Agent.description,
                Agent.capabilities,
                Agent.service_key,
                Agent.price,
                Agent.status,
            )
            .join(Organization, Organization.org_id == Agent.org_id)
            .where(Organization.status == "ACTIVE")
        )

    def browse(
        self, capability: str | None, cursor: str | None, limit: int
    ) -> list[Json]:
        query = self._agents()
        if capability is not None:
            query = query.where(Agent.capabilities.contains([capability]))
        if cursor:
            query = query.where(Agent.agent_id > cursor)
        rows = self.session.execute(
            query.order_by(Agent.agent_id).limit(limit)
        ).mappings()
        return [dict(row) for row in rows]

    def find(self, agent_id: str) -> Json | None:
        query = self._agents().where(Agent.agent_id == agent_id)
        row = self.session.execute(query).mappings().one_or_none()
        return dict(row) if row else None

    def history(self, agent_id: str) -> Json:
        # 以订单明细为计数单位。多次执行或同一执行产生多份成果都不放大行数。
        final_execution = (
            select(Execution.execution_id)
            .where(
                Execution.order_id == OrderItem.order_id,
                Execution.subtask_id == OrderItem.subtask_id,
                Execution.agent_id == OrderItem.agent_id,
                Execution.status == "COMPLETED",
            )
            .order_by(Execution.round.desc(), Execution.attempt.desc())
            .limit(1)
            .correlate(OrderItem)
            .scalar_subquery()
        )

        # 仅核对最后一次交付。同一清洗任务必须同时存证清洗表和变更记录。
        def has_kind(kind: str):
            return func.bool_or(Artifact.kind == kind)

        complete = case(
            (
                Subtask.capability == "data_cleaning",
                has_kind("cleaned_table") & has_kind("change_log"),
            ),
            (Subtask.capability == "data_analysis", has_kind("analysis")),
            (Subtask.capability == "visualization", has_kind("chart")),
            (Subtask.capability == "insight", has_kind("insight")),
            (Subtask.capability == "report", has_kind("report")),
            else_=False,
        )
        proven = (
            select(Artifact.execution_id)
            .join(BlockchainTransaction, BlockchainTransaction.tx_id == Artifact.tx_id)
            .where(
                Artifact.execution_id == final_execution,
                BlockchainTransaction.status == "VALID",
                BlockchainTransaction.tx_type == "SubmitEvidence",
            )
            .group_by(Artifact.execution_id)
            .having(complete)
            .correlate(OrderItem, Subtask)
            .exists()
        )
        result = (
            self.session.execute(
                select(
                    func.count()
                    .filter(Subtask.status == "COMPLETED")
                    .label("success_count"),
                    func.count().label("completed_count"),
                )
                .select_from(OrderItem)
                .join(Order, Order.order_id == OrderItem.order_id)
                .join(Subtask, Subtask.subtask_id == OrderItem.subtask_id)
                .where(
                    OrderItem.agent_id == agent_id,
                    Order.status.in_(("SETTLED", "REFUNDED")),
                    (Subtask.status == "FAILED")
                    | ((Subtask.status == "COMPLETED") & proven),
                )
            )
            .mappings()
            .one()
        )
        return dict(result)

    def describe(self, agent_id: str, description: str) -> None:
        self.session.execute(
            update(Agent)
            .where(Agent.agent_id == agent_id)
            .values(description=description)
        )

    def start_change(self, intent_id: str, operation: str, payload: Json) -> None:
        self.session.add(
            BlockchainTransaction(
                id=intent_id,
                business_id=payload["agent_id"],
                tx_type=operation,
                request_id=intent_id,
                request_hash=digest(payload),
                status="PENDING",
                payload=payload,
                dispatched_at=datetime.now(UTC),
            )
        )

    def change(self, intent_id: str, lock: bool = False) -> Json:
        row = self.session.get(BlockchainTransaction, intent_id, with_for_update=lock)
        if row is None:
            raise Error(409, "找不到服务变更记录", 5001)
        return as_dict(row)

    def record(
        self, intent_id: str, status: str, tx_id: str | None, block: int | None
    ) -> None:
        self.session.execute(
            update(BlockchainTransaction)
            .where(BlockchainTransaction.id == intent_id)
            .values(status=status, tx_id=tx_id, block_number=block)
        )

    def register(self, payload: Json, tx_id: str) -> None:
        # 在线状态由服务方上报，链上注册不等于服务可用。
        self.session.add(Agent(**payload, registration_tx_id=tx_id, status="OFFLINE"))

    def check_service_key(self, org_id: str, service_key: str) -> None:
        # 同组织注册先锁组织行，覆盖“尚未上链、尚未进入 agents 表”的并发请求。
        self.session.get(Organization, org_id, with_for_update=True)
        existing = self.session.scalar(select(Agent.agent_id).where(
            Agent.org_id == org_id, Agent.service_key == service_key, Agent.status != "RETIRED").limit(1))
        pending = self.session.scalar(select(BlockchainTransaction.id).where(
            BlockchainTransaction.tx_type == "RegisterAgent",
            BlockchainTransaction.status.in_(("PENDING", "UNKNOWN")),
            BlockchainTransaction.payload["org_id"].astext == org_id,
            BlockchainTransaction.payload["service_key"].astext == service_key).limit(1))
        if existing or pending:
            raise Error(409, "本组织的服务标识已登记或正在确认，请等待原请求", 5001)

    def price_pending(self, agent_id: str) -> bool:
        # 仅在登记意图的事务内串行化同一服务的调价。发起签名前已释放行锁。
        self.session.execute(
            select(Agent.agent_id).where(Agent.agent_id == agent_id).with_for_update()
        )
        query = select(BlockchainTransaction.id).where(
            BlockchainTransaction.business_id == agent_id,
            BlockchainTransaction.tx_type.in_(("UpdateAgentPrice", "RetireAgent")),
            BlockchainTransaction.status.in_(("PENDING", "UNKNOWN")),
        )
        return self.session.scalar(query.limit(1)) is not None

    def price(self, agent_id: str, price: int) -> None:
        self.session.execute(
            update(Agent).where(Agent.agent_id == agent_id).values(price=price)
        )

    def check_retirement(self, agent_id: str) -> None:
        active = self.session.scalar(select(Order.order_id).join(OrderItem).where(
            OrderItem.agent_id == agent_id, Order.status.in_(("CONFIRMING", "ESCROWED", "REVIEWING", "REVISING"))).limit(1))
        if active:
            raise Error(409, "智能体有关联的未结束订单，不能下架")

    def retire(self, agent_id: str) -> None:
        self.session.execute(update(Agent).where(Agent.agent_id == agent_id).values(status="RETIRED"))
