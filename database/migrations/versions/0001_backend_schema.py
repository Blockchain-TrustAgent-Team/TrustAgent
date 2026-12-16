"""建立平台业务表与幂等约束。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _timestamp(name):
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade():
    op.create_table(
        "blockchain_transactions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tx_id", sa.String(length=128), nullable=True),
        sa.Column("business_id", sa.String(length=64), nullable=False),
        sa.Column("tx_type", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("block_number", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("status IN ('PENDING','UNKNOWN','VALID','INVALID')"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tx_id"),
    )
    op.create_index(
        "ix_transactions_business",
        "blockchain_transactions",
        ["business_id", "tx_type"],
        unique=False,
    )
    op.create_table(
        "idempotency_requests",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("business_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("response", postgresql.JSONB(), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("actor_id", "operation", "idempotency_key"),
    )
    op.create_table(
        "organizations",
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("msp_id", sa.String(length=64), nullable=False),
        sa.Column("org_type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("org_id"),
        sa.UniqueConstraint("msp_id"),
    )
    op.create_table(
        "agents",
        sa.Column("agent_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("capabilities", postgresql.JSONB(), nullable=False),
        sa.Column("price", sa.BigInteger(), nullable=False),
        sa.Column("service_key", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("completed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("success_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("registration_tx_id", sa.String(length=128), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("status IN ('AVAILABLE','BUSY','OFFLINE')"),
        sa.CheckConstraint("completed_count >= success_count AND success_count >= 0"),
        sa.CheckConstraint("price >= 0"),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.org_id"],
        ),
        sa.PrimaryKeyConstraint("agent_id"),
    )
    op.create_table(
        "users",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("nickname", sa.String(length=64), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("fabric_identity_id", sa.String(length=128), nullable=True),
        sa.Column("wallet_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("role IN ('CLIENT','PROVIDER','SUPERVISOR','ADMIN')"),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.org_id"],
        ),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("fabric_identity_id"),
        sa.UniqueConstraint("username"),
    )
    op.create_table(
        "tasks",
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("task_type", sa.String(length=32), nullable=False),
        sa.Column("requirements", postgresql.JSONB(), nullable=False),
        sa.Column(
            "input_file_ids", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("jsonb_typeof(input_file_ids) = 'array'"),
        sa.CheckConstraint("revision >= 1"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
        ),
        sa.PrimaryKeyConstraint("task_id"),
    )
    op.create_index(
        "ix_tasks_owner_cursor",
        "tasks",
        ["user_id", "created_at", "task_id"],
        unique=False,
    )
    op.create_table(
        "files",
        sa.Column("file_id", sa.String(length=64), nullable=False),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=True),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("size_bytes >= 0"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.task_id"],
        ),
        sa.PrimaryKeyConstraint("file_id"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index(op.f("ix_files_task_id"), "files", ["task_id"], unique=False)
    op.create_table(
        "task_plans",
        sa.Column("plan_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("task_revision", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("plan_content", postgresql.JSONB(), nullable=False),
        sa.Column("plan_hash", sa.CHAR(length=64), nullable=True),
        sa.Column("total_amount", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint(
            "status NOT IN ('QUOTED','CONFIRMED') OR plan_hash IS NOT NULL"
        ),
        sa.CheckConstraint("task_revision >= 1 AND version >= 1"),
        sa.CheckConstraint("total_amount >= 0"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.task_id"],
        ),
        sa.PrimaryKeyConstraint("plan_id"),
        sa.UniqueConstraint("task_id", "version"),
    )
    op.create_table(
        "orders",
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("plan_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("total_amount", sa.BigInteger(), nullable=False),
        sa.Column("escrow_amount", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("escrow_tx_id", sa.String(length=128), nullable=True),
        sa.Column("settlement_tx_id", sa.String(length=128), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refund_reason", sa.String(length=64), nullable=True),
        sa.Column("refund_tx_id", sa.String(length=128), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("refund_reason IN ('EXECUTION_FAILED','REVIEW_REJECTED')"),
        sa.CheckConstraint(
            "status <> 'REFUNDED' OR (refund_reason IS NOT NULL AND refund_tx_id IS NOT NULL)"
        ),
        sa.CheckConstraint(
            "status IN ('CONFIRMING','INVALID','ESCROWED','REVIEWING','REVISING','SETTLED','REFUNDED')"
        ),
        sa.CheckConstraint(
            "total_amount >= 0 AND escrow_amount = CASE WHEN status IN ('ESCROWED','REVIEWING','REVISING') THEN total_amount ELSE 0 END"
        ),
        sa.CheckConstraint("settlement_tx_id IS NULL OR refund_tx_id IS NULL"),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["task_plans.plan_id"],
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.task_id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
        ),
        sa.PrimaryKeyConstraint("order_id"),
    )
    op.create_index(
        "uq_orders_active_task",
        "orders",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'INVALID'"),
    )
    op.create_table(
        "subtasks",
        sa.Column("subtask_id", sa.String(length=64), nullable=False),
        sa.Column("plan_id", sa.String(length=64), nullable=False),
        sa.Column("agent_id", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("capability", sa.String(length=64), nullable=False),
        sa.Column(
            "dependencies", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column("quoted_price", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("quoted_price >= 0"),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.agent_id"],
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["task_plans.plan_id"],
        ),
        sa.PrimaryKeyConstraint("subtask_id"),
    )
    op.create_index(op.f("ix_subtasks_plan_id"), "subtasks", ["plan_id"], unique=False)
    op.create_table(
        "executions",
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("parent_execution_id", sa.String(length=64), nullable=True),
        sa.Column("subtask_id", sa.String(length=64), nullable=True),
        sa.Column("agent_id", sa.String(length=64), nullable=True),
        sa.Column("round", sa.Integer(), server_default="1", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metrics", postgresql.JSONB(), nullable=True),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint(
            "(parent_execution_id IS NULL) = (subtask_id IS NULL) AND (parent_execution_id IS NULL) = (agent_id IS NULL)"
        ),
        sa.CheckConstraint("round IN (1,2) AND attempt IN (1,2)"),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.agent_id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.order_id"],
        ),
        sa.ForeignKeyConstraint(
            ["parent_execution_id"],
            ["executions.execution_id"],
        ),
        sa.ForeignKeyConstraint(
            ["subtask_id"],
            ["subtasks.subtask_id"],
        ),
        sa.PrimaryKeyConstraint("execution_id"),
        sa.UniqueConstraint("parent_execution_id", "subtask_id", "attempt"),
    )
    op.create_index(
        "uq_executions_root",
        "executions",
        ["order_id", "round"],
        unique=True,
        postgresql_where=sa.text("parent_execution_id IS NULL"),
    )
    op.create_table(
        "order_items",
        sa.Column("item_id", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("subtask_id", sa.String(length=64), nullable=False),
        sa.Column("agent_id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("locked_price", sa.BigInteger(), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint("locked_price >= 0"),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.agent_id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.order_id"],
        ),
        sa.ForeignKeyConstraint(
            ["org_id"],
            ["organizations.org_id"],
        ),
        sa.ForeignKeyConstraint(
            ["subtask_id"],
            ["subtasks.subtask_id"],
        ),
        sa.PrimaryKeyConstraint("item_id"),
        sa.UniqueConstraint("order_id", "subtask_id"),
    )
    op.create_index(
        "ix_order_items_agent", "order_items", ["agent_id", "order_id"], unique=False
    )
    op.create_table(
        "point_transactions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("wallet_id", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("tx_id", sa.String(length=128), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint("type IN ('ESCROW','PAYMENT','INCOME','REFUND')"),
        sa.CheckConstraint("amount >= 0"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.order_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tx_id", "wallet_id", "type"),
    )
    op.create_table(
        "reviews",
        sa.Column("review_id", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("manifest", postgresql.JSONB(), nullable=False),
        sa.Column("artifact_manifest_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("ai_report_file_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        _timestamp("updated_at"),
        _timestamp("created_at"),
        sa.CheckConstraint("status IN ('OPEN','DISPUTED','APPROVED','REJECTED')"),
        sa.CheckConstraint("round IN (1,2)"),
        sa.ForeignKeyConstraint(
            ["ai_report_file_id"],
            ["files.file_id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.order_id"],
        ),
        sa.PrimaryKeyConstraint("review_id"),
        sa.UniqueConstraint("order_id", "round"),
    )
    op.create_table(
        "artifacts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("file_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("tx_id", sa.String(length=128), nullable=True),
        _timestamp("created_at"),
        sa.CheckConstraint("version >= 1"),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["executions.execution_id"],
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.file_id"],
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.task_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artifact_id", "version"),
        sa.UniqueConstraint("file_id"),
    )
    op.create_table(
        "execution_logs",
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=True),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        _timestamp("created_at"),
        sa.CheckConstraint("seq >= 1"),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["executions.execution_id"],
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.task_id"],
        ),
        sa.PrimaryKeyConstraint("event_id"),
        sa.UniqueConstraint("task_id", "seq"),
    )
    op.create_table(
        "review_votes",
        sa.Column("vote_id", sa.String(length=64), nullable=False),
        sa.Column("review_id", sa.String(length=64), nullable=False),
        sa.Column("voter_id", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("rejected_artifact_ids", postgresql.JSONB(), nullable=True),
        sa.Column("tx_id", sa.String(length=128), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint("decision IN ('APPROVE','REJECT')"),
        sa.ForeignKeyConstraint(
            ["review_id"],
            ["reviews.review_id"],
        ),
        sa.PrimaryKeyConstraint("vote_id"),
        sa.UniqueConstraint("review_id", "role"),
        sa.UniqueConstraint("review_id", "voter_id"),
    )


def downgrade():
    op.drop_table("review_votes")
    op.drop_table("execution_logs")
    op.drop_table("artifacts")
    op.drop_table("reviews")
    op.drop_table("point_transactions")
    op.drop_index("ix_order_items_agent", table_name="order_items")
    op.drop_table("order_items")
    op.drop_index(
        "uq_executions_root",
        table_name="executions",
        postgresql_where=sa.text("parent_execution_id IS NULL"),
    )
    op.drop_table("executions")
    op.drop_index(op.f("ix_subtasks_plan_id"), table_name="subtasks")
    op.drop_table("subtasks")
    op.drop_index(
        "uq_orders_active_task",
        table_name="orders",
        postgresql_where=sa.text("status <> 'INVALID'"),
    )
    op.drop_table("orders")
    op.drop_table("task_plans")
    op.drop_index(op.f("ix_files_task_id"), table_name="files")
    op.drop_table("files")
    op.drop_index("ix_tasks_owner_cursor", table_name="tasks")
    op.drop_table("tasks")
    op.drop_table("users")
    op.drop_table("agents")
    op.drop_table("organizations")
    op.drop_table("idempotency_requests")
    op.drop_index("ix_transactions_business", table_name="blockchain_transactions")
    op.drop_table("blockchain_transactions")
