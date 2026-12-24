"""平台业务表。积分余额与签名凭证不在这里维护。"""

from datetime import datetime
from typing import Annotated

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base

Key = Annotated[str, mapped_column(String(64), primary_key=True)]
Identifier = Annotated[str, mapped_column(String(64))]
TxId = Annotated[str, mapped_column(String(128))]
Digest = Annotated[str, mapped_column(CHAR(64))]
Status = Annotated[str, mapped_column(String(32))]
Timestamp = Annotated[datetime, mapped_column(DateTime(timezone=True))]


class Created:
    created_at: Mapped[Timestamp] = mapped_column(server_default=func.now())


class Mutable(Created):
    updated_at: Mapped[Timestamp] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )


class Organization(Mutable, Base):
    __tablename__ = "organizations"

    org_id: Mapped[Key]
    name: Mapped[str] = mapped_column(String(100))
    msp_id: Mapped[Identifier] = mapped_column(unique=True)
    org_type: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[Status]


class User(Mutable, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('CLIENT','PROVIDER','SUPERVISOR','ADMIN')"),
    )

    user_id: Mapped[Key]
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"))
    username: Mapped[Identifier] = mapped_column(unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    nickname: Mapped[Identifier | None]
    role: Mapped[str] = mapped_column(String(32))
    fabric_identity_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    wallet_id: Mapped[Identifier | None]
    status: Mapped[Status]


class Agent(Mutable, Base):
    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint("price >= 0"),
        CheckConstraint("completed_count >= success_count AND success_count >= 0"),
        CheckConstraint("status IN ('AVAILABLE','BUSY','OFFLINE','RETIRED')", name="ck_agents_status"),
    )

    agent_id: Mapped[Key]
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    capabilities: Mapped[list[str]] = mapped_column(JSONB)
    price: Mapped[int] = mapped_column(BigInteger)
    service_key: Mapped[str] = mapped_column(String(100))
    status: Mapped[Status]
    completed_count: Mapped[int] = mapped_column(server_default="0")
    success_count: Mapped[int] = mapped_column(server_default="0")
    registration_tx_id: Mapped[TxId | None]


class Task(Mutable, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("revision >= 1"),
        CheckConstraint("jsonb_typeof(input_file_ids) = 'array'"),
        Index("ix_tasks_owner_cursor", "user_id", "created_at", "task_id"),
    )

    task_id: Mapped[Key]
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    task_type: Mapped[str] = mapped_column(String(32))
    requirements: Mapped[list[str]] = mapped_column(JSONB)
    # 文件元数据由 files 维护，这里只记录参与摘要计算的顺序。
    input_file_ids: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    revision: Mapped[int] = mapped_column(server_default="1")
    status: Mapped[Status]
    deadline: Mapped[Timestamp | None]
    cancel_reason: Mapped[str | None] = mapped_column(Text)


class TaskPlan(Mutable, Base):
    __tablename__ = "task_plans"
    __table_args__ = (
        UniqueConstraint("task_id", "version"),
        CheckConstraint("task_revision >= 1 AND version >= 1"),
        CheckConstraint("total_amount >= 0"),
        CheckConstraint(
            "status NOT IN ('QUOTED','CONFIRMED') OR plan_hash IS NOT NULL"
        ),
    )

    plan_id: Mapped[Key]
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"))
    task_revision: Mapped[int]
    version: Mapped[int]
    plan_content: Mapped[dict] = mapped_column(JSONB)
    plan_hash: Mapped[Digest | None]
    total_amount: Mapped[int] = mapped_column(BigInteger, server_default="0")
    status: Mapped[Status]


class Subtask(Mutable, Base):
    __tablename__ = "subtasks"
    __table_args__ = (CheckConstraint("quoted_price >= 0"),)

    subtask_id: Mapped[Key]
    plan_id: Mapped[str] = mapped_column(ForeignKey("task_plans.plan_id"), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.agent_id"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text)
    capability: Mapped[Identifier]
    dependencies: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    quoted_price: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[Status]
    reason: Mapped[str | None] = mapped_column(Text)


class Order(Mutable, Base):
    __tablename__ = "orders"
    __table_args__ = (
        # 待核验及所有已生效订单均占用名额，只有证实无效的尝试可让位。
        Index(
            "uq_orders_active_task",
            "task_id",
            unique=True,
            postgresql_where=text("status <> 'INVALID'"),
        ),
        CheckConstraint(
            "status IN ('CONFIRMING','INVALID','ESCROWED','REVIEWING','REVISING','SETTLED','REFUNDED')"
        ),
        CheckConstraint(
            "total_amount >= 0 AND escrow_amount = CASE WHEN status IN ('ESCROWED','REVIEWING','REVISING') THEN total_amount ELSE 0 END"
        ),
        CheckConstraint("settlement_tx_id IS NULL OR refund_tx_id IS NULL"),
        CheckConstraint("refund_reason IN ('EXECUTION_FAILED','REVIEW_REJECTED')"),
        CheckConstraint(
            "status <> 'REFUNDED' OR (refund_reason IS NOT NULL AND refund_tx_id IS NOT NULL)"
        ),
    )

    order_id: Mapped[Key]
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"))
    plan_id: Mapped[str] = mapped_column(ForeignKey("task_plans.plan_id"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"))
    total_amount: Mapped[int] = mapped_column(BigInteger)
    escrow_amount: Mapped[int] = mapped_column(BigInteger, server_default="0")
    status: Mapped[Status]
    escrow_tx_id: Mapped[TxId | None]
    settlement_tx_id: Mapped[TxId | None]
    settled_at: Mapped[Timestamp | None]
    refund_reason: Mapped[str | None] = mapped_column(String(64))
    refund_tx_id: Mapped[TxId | None]


class OrderItem(Created, Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "subtask_id"),
        CheckConstraint("locked_price >= 0"),
        Index("ix_order_items_agent", "agent_id", "order_id"),
    )

    item_id: Mapped[Key]
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    subtask_id: Mapped[str] = mapped_column(ForeignKey("subtasks.subtask_id"))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"))
    locked_price: Mapped[int] = mapped_column(BigInteger)


class Execution(Mutable, Base):
    __tablename__ = "executions"
    __table_args__ = (
        Index(
            "uq_executions_root",
            "order_id",
            "round",
            unique=True,
            postgresql_where=text("parent_execution_id IS NULL"),
        ),
        UniqueConstraint("parent_execution_id", "subtask_id", "attempt"),
        CheckConstraint("round IN (1,2) AND attempt IN (1,2)"),
        CheckConstraint(
            "(parent_execution_id IS NULL) = (subtask_id IS NULL) AND (parent_execution_id IS NULL) = (agent_id IS NULL)"
        ),
    )

    execution_id: Mapped[Key]
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    parent_execution_id: Mapped[str | None] = mapped_column(
        ForeignKey("executions.execution_id")
    )
    subtask_id: Mapped[str | None] = mapped_column(ForeignKey("subtasks.subtask_id"))
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.agent_id"))
    round: Mapped[int] = mapped_column(server_default="1")
    attempt: Mapped[int] = mapped_column(server_default="1")
    status: Mapped[Status]
    started_at: Mapped[Timestamp | None]
    ended_at: Mapped[Timestamp | None]
    metrics: Mapped[dict | None] = mapped_column(JSONB)


class ExecutionLog(Created, Base):
    __tablename__ = "execution_logs"
    __table_args__ = (UniqueConstraint("task_id", "seq"), CheckConstraint("seq >= 1"))

    event_id: Mapped[Key]
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"))
    execution_id: Mapped[str | None] = mapped_column(
        ForeignKey("executions.execution_id")
    )
    seq: Mapped[int] = mapped_column(BigInteger)
    event_type: Mapped[Identifier]
    occurred_at: Mapped[Timestamp]
    message: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSONB)


class File(Mutable, Base):
    __tablename__ = "files"
    __table_args__ = (CheckConstraint("size_bytes >= 0"),)

    file_id: Mapped[Key]
    owner_id: Mapped[Identifier]
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.task_id"), index=True)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[Digest]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mime_type: Mapped[str] = mapped_column(String(128))


class Artifact(Created, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("artifact_id", "version"),
        CheckConstraint("version >= 1"),
    )

    id: Mapped[Key]
    artifact_id: Mapped[Identifier]
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"))
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.execution_id"))
    file_id: Mapped[str] = mapped_column(ForeignKey("files.file_id"), unique=True)
    kind: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(server_default="1")
    tx_id: Mapped[TxId | None]


class Review(Mutable, Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("order_id", "round"),
        CheckConstraint("round IN (1,2)"),
        CheckConstraint("status IN ('OPEN','DISPUTED','APPROVED','REJECTED')"),
        CheckConstraint("review_policy IN ('MULTI_V1','BUYER_V1')", name="ck_reviews_policy"),
    )

    review_id: Mapped[Key]
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    review_policy: Mapped[str] = mapped_column(String(32), server_default="MULTI_V1")
    round: Mapped[int]
    manifest: Mapped[list[dict]] = mapped_column(JSONB)
    artifact_manifest_hash: Mapped[Digest]
    ai_report_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.file_id"))
    status: Mapped[Status]


class ReviewVote(Created, Base):
    __tablename__ = "review_votes"
    __table_args__ = (
        UniqueConstraint("review_id", "voter_id"),
        UniqueConstraint("review_id", "role"),
        CheckConstraint("decision IN ('APPROVE','REJECT')"),
    )

    vote_id: Mapped[Key]
    review_id: Mapped[str] = mapped_column(ForeignKey("reviews.review_id"))
    voter_id: Mapped[Identifier]
    role: Mapped[str] = mapped_column(String(32))
    decision: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(Text)
    rejected_artifact_ids: Mapped[list[str] | None] = mapped_column(JSONB)
    tx_id: Mapped[TxId]


class PointTransaction(Created, Base):
    __tablename__ = "point_transactions"
    __table_args__ = (
        UniqueConstraint("tx_id", "wallet_id", "type"),
        CheckConstraint("amount >= 0"),
        CheckConstraint("type IN ('ESCROW','PAYMENT','INCOME','REFUND')"),
    )

    id: Mapped[Key]
    wallet_id: Mapped[Identifier]
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    type: Mapped[str] = mapped_column(String(32))
    tx_id: Mapped[TxId]


class BlockchainTransaction(Mutable, Base):
    __tablename__ = "blockchain_transactions"
    __table_args__ = (
        Index("ix_transactions_business", "business_id", "tx_type"),
        CheckConstraint("status IN ('PENDING','UNKNOWN','VALID','INVALID')"),
    )

    id: Mapped[Key]
    tx_id: Mapped[TxId | None] = mapped_column(unique=True)
    business_id: Mapped[Identifier]
    tx_type: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[Identifier]
    request_hash: Mapped[Digest]
    block_number: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[Status]
    payload: Mapped[dict | None] = mapped_column(JSONB)
    dispatched_at: Mapped[Timestamp | None]


class IdempotencyRequest(Mutable, Base):
    __tablename__ = "idempotency_requests"
    __table_args__ = (UniqueConstraint("actor_id", "operation", "idempotency_key"),)

    id: Mapped[Key]
    actor_id: Mapped[Identifier]
    operation: Mapped[Identifier]
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[Digest]
    business_id: Mapped[Identifier]
    status: Mapped[Status]
    response: Mapped[dict | None] = mapped_column(JSONB)
