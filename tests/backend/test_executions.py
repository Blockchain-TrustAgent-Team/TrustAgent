from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.bridge import Event
from backend.app.core.wiring import get_executions, get_results
from backend.app.domain.common import Error
from backend.app.models import (
    Execution,
    Task,
)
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
