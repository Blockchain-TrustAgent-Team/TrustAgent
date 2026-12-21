from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.bridge import Event
from backend.app.core.wiring import get_executions, get_results
from backend.app.domain.common import Error
from backend.app.models import (
    BlockchainTransaction,
    Execution,
    ExecutionLog,
    IdempotencyRequest,
    Order,
    Review,
    Subtask,
    Task,
)
from backend.app.repositories.common import RequestRepository
from backend.app.services.results import VerifiedResult


@pytest.fixture
def escrowed(client, headers, quoted):
    task_id, body = quoted()
    response = client.post(
        f"/api/v1/tasks/{task_id}/confirm", headers=headers(), json=body
    )
    assert response.status_code == 202, response.text
    order_id = response.json()["data"]["order_id"]
    results = get_results()
    snap = results.claim(order_id)["snapshot"]
    receipt = VerifiedResult(
        order_id,
        task_id,
        snap["plan_hash"],
        snap["total_amount"],
        "ESCROW",
        "VALID",
        "tx-1",
    )
    assert results.apply(receipt)
    return receipt


@pytest.fixture
def start_event(escrowed):
    service = get_executions()
    root_id = service.register_execution(escrowed.order_id)["execution_id"]
    ack = service.acknowledge_execution(root_id)
    assert ack["execution_id"] == root_id and ack["status"] == "RUNNING"
    assert service.acknowledge_execution(root_id) == ack
    sample = Path("docs/examples/execution_event.json")
    event = Event.model_validate_json(sample.read_bytes())
    event.task_id = escrowed.task_id
    event.payload["parent_execution_id"] = root_id
    return event


def test_concurrent_registration_dispatches_one_root(escrowed, engine):
    barrier = Barrier(2, timeout=10)

    def register():
        barrier.wait()
        return get_executions().register_execution(escrowed.order_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(register) for _ in range(2)]
        first, second = [f.result() for f in futures]
    assert first["execution_id"] == second["execution_id"]
    assert first["status"] == second["status"] == "PENDING"
    assert sorted([first["dispatch"], second["dispatch"]]) == [False, True]
    with Session(engine) as db:
        assert db.scalars(select(Execution.execution_id)).one() == first["execution_id"]
        assert db.get(Task, escrowed.task_id).status == "ESCROWED"


def test_late_ack_cannot_restart_refunded_task(escrowed, engine):
    service = get_executions()
    eid = service.register_execution(escrowed.order_id)["execution_id"]
    refund = replace(
        escrowed, action="REFUND", tx_id="tx-refund", refund_reason="EXECUTION_FAILED"
    )
    assert get_results().apply(refund)
    with pytest.raises(Error) as exc:
        service.acknowledge_execution(eid)
    assert exc.value.status == 409
    with Session(engine) as db:
        assert db.get(Task, escrowed.task_id).status == "REFUNDED"
        assert db.get(Execution, eid).started_at is None


def test_event_rollback_and_same_key_retry(start_event, engine, monkeypatch):
    service, event = get_executions(), start_event
    subtask_id = event.payload["subtask_id"]
    latest = select(func.max(ExecutionLog.seq)).filter_by(task_id=event.task_id)
    with Session(engine) as db:
        previous_seq = db.scalar(latest)
        previous_status = db.get(Subtask, subtask_id).status

    def fail_after_log(repo, *args, **kwargs):
        assert repo.session.get(ExecutionLog, event.event_id) is not None
        raise RuntimeError("模拟回执保存失败")

    with monkeypatch.context() as patch:
        patch.setattr(RequestRepository, "finish", fail_after_log)
        with pytest.raises(RuntimeError, match="模拟回执保存失败"):
            service.apply_event(event, "retry-event")
    with Session(engine) as db:
        assert db.get(Execution, event.execution_id) is None
        assert db.get(Subtask, subtask_id).status == previous_status
        assert db.get(ExecutionLog, event.event_id) is None
        claim = select(IdempotencyRequest.id).filter_by(idempotency_key="retry-event")
        assert db.scalar(claim) is None

    receipt = service.apply_event(event, "retry-event")
    assert receipt["seq"] == previous_seq + 1
    assert receipt["input_files"] == ["FIL-002", "FIL-001"]
    assert service.apply_event(event, "retry-event") == receipt
    assert service.apply_event(event, "other-key") == receipt
    changed = event.model_copy(update={"event_id": "EVT-other"})
    with pytest.raises(Error) as exc:
        service.apply_event(changed, "retry-event")
    assert exc.value.status == 409
    with Session(engine) as db:
        assert db.scalar(latest) == receipt["seq"]


def test_unverified_failure_cannot_unlock_retry(start_event, engine):
    service, event = get_executions(), start_event
    service.apply_event(event, "start")
    failure = event.model_copy(
        update={
            "event_id": "EVT-fail",
            "event_type": "AGENT_FAILED",
            "payload": {**event.payload, "failure_tx_id": "tx-unverified"},
        }
    )
    retry = event.model_copy(
        update={
            "event_id": "EVT-retry",
            "execution_id": "EXE-retry",
            "payload": {**event.payload, "attempt": 2},
        }
    )
    for denied in (failure, retry):
        with pytest.raises(Error) as exc:
            service.apply_event(denied, denied.event_id)
        assert exc.value.status == 409
    with Session(engine) as db:
        assert db.get(Execution, event.execution_id).status == "RUNNING"
        assert db.get(Execution, retry.execution_id) is None
        assert db.get(ExecutionLog, failure.event_id) is None
        assert db.get(ExecutionLog, retry.event_id) is None


def test_log_replay_preserves_sequence_and_rejects_changed_payload(start_event):
    service = get_executions()
    root = start_event.payload["parent_execution_id"]

    def append(status):
        return service.append_log(
            start_event.task_id,
            "EXECUTION_STARTED",
            {"status": status},
            execution_id=root,
            event_id="EVT-log",
            at=start_event.occurred_at,
        )

    receipt = append("RUNNING")
    assert receipt["event_id"] == "EVT-log" and receipt["seq"] > 0
    assert append("RUNNING") == receipt
    with pytest.raises(Error) as exc:
        append("FAILED")
    assert exc.value.status == 409


def test_execution_details_and_logs_require_owner(start_event, client, headers):
    event = start_event
    service = get_executions()
    receipt = service.apply_event(event, "start")
    root = event.payload["parent_execution_id"]
    path = f"/api/v1/executions/{root}"
    logs = f"/api/v1/tasks/{event.task_id}/logs"
    for user in ("provider2", "buyer2"):
        assert client.get(path, headers=headers(user)).status_code == 403
        assert client.get(logs, headers=headers(user)).status_code == 403
    data = client.get(path, headers=headers()).json()["data"]
    assert {row["execution_id"] for row in data["items"]} == {root, event.execution_id}
    page = client.get(logs, headers=headers()).json()["data"]
    assert page["items"][-1]["seq"] == receipt["seq"]
    assert "_hash" not in page["items"][-1]["payload"]


def test_verified_failure_allows_one_retry_and_revokes_input_access(
    start_event, engine
):
    service = get_executions()
    receipt = service.apply_event(start_event, "start")
    eid = start_event.execution_id
    assert "input_files" in receipt
    with Session(engine) as db, db.begin():
        db.add(
            BlockchainTransaction(
                id="BTX-failed",
                business_id=eid,
                tx_type="RecordFailure",
                tx_id="tx-failed",
                request_id="REQ-failed",
                request_hash="a" * 64,
                status="VALID",
            )
        )
    terminal = {"status": "FAILED", "failure_tx_id": "tx-failed"}
    failure = service.recover_terminal(start_event.task_id, eid, terminal)
    assert failure["seq"] == receipt["seq"] + 1
    assert service.recover_terminal(start_event.task_id, eid, terminal) is None
    replay = service.apply_event(start_event, "start")
    assert replay == {"event_id": receipt["event_id"], "seq": receipt["seq"]}
    retry = start_event.model_copy(
        update={
            "event_id": "EVT-retry",
            "execution_id": "EXE-retry",
            "payload": {**start_event.payload, "attempt": 2},
        }
    )
    assert service.apply_event(retry, "retry")["seq"] == failure["seq"] + 1
    duplicate = retry.model_copy(
        update={"event_id": "EVT-dup", "execution_id": "EXE-dup"}
    )
    with pytest.raises(Error) as exc:
        service.apply_event(duplicate, "duplicate")
    assert exc.value.status == 409
    with Session(engine) as db:
        assert db.get(Execution, "EXE-dup") is None
        assert db.get(ExecutionLog, "EVT-dup") is None


def test_revision_replays_only_original_request(start_event, engine, client, headers):
    service = get_executions()
    first_id = start_event.payload["parent_execution_id"]
    with Session(engine) as db, db.begin():
        root = db.get(Execution, first_id)
        root.status = "COMPLETED"
        order_id = root.order_id
        order = db.get(Order, order_id)
        order.status = db.get(Task, start_event.task_id).status = "REVISING"
        for sub in db.scalars(select(Subtask).filter_by(plan_id=order.plan_id)):
            sub.status = "COMPLETED"
        db.add(
            Review(
                review_id="REV-1",
                order_id=order_id,
                round=1,
                status="REJECTED",
                manifest=[],
                artifact_manifest_hash="b" * 64,
            )
        )
    args = dict(review_id="REV-1", subtask_ids=["SUB-003"], reason="重做图表")
    registered = service.register_execution(order_id, **args)
    assert registered["dispatch"]
    assert registered["snapshot"]["prior_execution_id"] == first_id
    eid = registered["execution_id"]
    assert not service.register_execution(order_id, **args)["dispatch"]
    with pytest.raises(Error) as exc:
        service.register_execution(order_id, **{**args, "reason": "另一个原因"})
    assert exc.value.status == 409
    assert service.acknowledge_execution(eid)["status"] == "RUNNING"
    execution = client.get(f"/api/v1/executions/{eid}", headers=headers()).json()[
        "data"
    ]
    assert execution["items"][0]["metrics"] == {"rebuild": ["SUB-003", "SUB-005"]}
    with Session(engine) as db:
        assert db.get(Subtask, "SUB-003").status == "PENDING"
        assert db.get(Subtask, "SUB-005").status == "PENDING"
        assert db.get(Subtask, "SUB-004").status == "COMPLETED"
