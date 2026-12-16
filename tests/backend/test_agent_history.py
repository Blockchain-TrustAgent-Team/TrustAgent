from sqlalchemy.orm import Session

from backend.app.models import (
    Artifact,
    BlockchainTransaction,
    Execution,
    File,
    Order,
    OrderItem,
    Subtask,
    Task,
    TaskPlan,
)


def test_repeated_delivery_counts_once(client, headers, engine):
    with Session(engine) as s, s.begin():
        s.add(
            Task(
                task_id="t",
                user_id="USR-001",
                title="t",
                task_type="DATA_ANALYSIS",
                description="d",
                requirements=[],
                status="COMPLETED",
            )
        )
        s.flush()
        s.add(
            TaskPlan(
                plan_id="p",
                task_id="t",
                version=1,
                task_revision=1,
                plan_hash="a" * 64,
                plan_content={},
                total_amount=600,
                status="CONFIRMED",
            )
        )
        s.flush()
        s.add(
            Order(
                order_id="o",
                task_id="t",
                user_id="USR-001",
                plan_id="p",
                status="SETTLED",
                total_amount=600,
                settlement_tx_id="settled",
            )
        )
        for state in ("FAILED", "COMPLETED", "PENDING"):
            s.add(
                Subtask(
                    subtask_id=state,
                    plan_id="p",
                    agent_id="AGT-002",
                    name="n",
                    description="d",
                    capability="data_analysis",
                    status=state,
                )
            )
            s.flush()
            s.add(
                OrderItem(
                    item_id=state,
                    order_id="o",
                    subtask_id=state,
                    agent_id="AGT-002",
                    org_id="ORG-002",
                    locked_price=200,
                )
            )
        for i in (1, 2):
            s.add(
                File(
                    file_id=f"history-{i}",
                    owner_id="USR-001",
                    task_id="t",
                    storage_key=f"history-{i}",
                    filename="analysis.json",
                    sha256="0" * 64,
                    size_bytes=1,
                    mime_type="application/json",
                )
            )
            s.add(
                Execution(
                    execution_id=f"root{i}", order_id="o", round=i, status="COMPLETED"
                )
            )
            s.flush()
            s.add(
                Execution(
                    execution_id=f"child{i}",
                    parent_execution_id=f"root{i}",
                    order_id="o",
                    subtask_id="COMPLETED",
                    agent_id="AGT-002",
                    round=i,
                    status="COMPLETED",
                )
            )
            s.flush()
            s.add(
                Artifact(
                    id=str(i),
                    artifact_id="a",
                    task_id="t",
                    execution_id=f"child{i}",
                    file_id=f"history-{i}",
                    kind="analysis",
                    version=i,
                    tx_id=str(i),
                )
            )
            s.add(
                BlockchainTransaction(
                    id=str(i),
                    tx_id=str(i),
                    business_id="a",
                    tx_type="SubmitEvidence",
                    request_id=str(i),
                    request_hash="0" * 64,
                    status="VALID",
                )
            )
    response = client.get("/api/v1/agents/AGT-002/history", headers=headers())
    assert response.json()["data"] == {
        "agent_id": "AGT-002",
        "completed_count": 2,
        "success_count": 1,
    }
    with Session(engine) as s, s.begin():
        s.get(BlockchainTransaction, "2").status = "PENDING"
    response = client.get("/api/v1/agents/AGT-002/history", headers=headers())
    assert response.json()["data"]["success_count"] == 0
