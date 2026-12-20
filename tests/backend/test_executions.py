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
    Execution,
    ExecutionLog,
    IdempotencyRequest,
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
