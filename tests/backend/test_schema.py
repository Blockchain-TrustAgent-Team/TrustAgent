"""在迁移后的测试库上核对约束，不依赖预置账号。"""

import pytest
from sqlalchemy import insert, inspect
from sqlalchemy.exc import IntegrityError

from backend.app.models import Base, Order, Organization, Task, TaskPlan, User


def test_schema(engine):
    db = inspect(engine)
    assert len(Base.metadata.tables) == 17
    assert set(Base.metadata.tables) <= set(db.get_table_names())
    for table, expected in {
        "task_plans": [("task_id", "version")],
        "order_items": [("order_id", "subtask_id")],
        "execution_logs": [("task_id", "seq")],
        "artifacts": [("artifact_id", "version")],
        "reviews": [("order_id", "round")],
        "review_votes": [("review_id", "voter_id"), ("review_id", "role")],
        "point_transactions": [("tx_id", "wallet_id", "type")],
        "blockchain_transactions": [("tx_id",)],
        "idempotency_requests": [("actor_id", "operation", "idempotency_key")],
    }.items():
        keys = {tuple(c["column_names"]) for c in db.get_unique_constraints(table)}
        assert set(expected) <= keys, table


def test_invalid_attempt_is_the_only_reusable_order_slot(engine):
    # 关闭连接即回滚，本用例不依赖应用层的状态检查。
    with engine.connect() as conn:
        conn.execute(
            insert(Organization).values(
                org_id="ORG-test",
                msp_id="test",
                name="测试",
                org_type="CLIENT",
                status="ACTIVE",
            )
        )
        conn.execute(
            insert(User).values(
                user_id="USR-test",
                org_id="ORG-test",
                username="schema-test",
                password_hash="unused",
                role="CLIENT",
                status="ACTIVE",
            )
        )
        conn.execute(
            insert(Task).values(
                task_id="TSK-test",
                user_id="USR-test",
                title="测试",
                description="测试",
                task_type="TEST",
                requirements=[],
                status="CONFIRMING",
            )
        )
        conn.execute(
            insert(TaskPlan).values(
                plan_id="PLN-test",
                task_id="TSK-test",
                task_revision=1,
                version=1,
                plan_content={},
                status="QUOTED",
                plan_hash="a" * 64,
                total_amount=10,
            )
        )
        order = insert(Order).values(
            task_id="TSK-test", user_id="USR-test", plan_id="PLN-test", total_amount=10
        )
        conn.execute(order.values(order_id="ORD-invalid", status="INVALID"))
        conn.execute(order.values(order_id="ORD-current", status="CONFIRMING"))
        with pytest.raises(IntegrityError) as error:
            conn.execute(order.values(order_id="ORD-duplicate", status="CONFIRMING"))
        assert error.value.orig.diag.constraint_name == "uq_orders_active_task"
