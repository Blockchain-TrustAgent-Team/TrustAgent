from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.wiring import get_results
from backend.app.domain.common import Error
from backend.app.models import (
    BlockchainTransaction,
    ExecutionLog,
    Order,
    PointTransaction,
    Review,
    Task,
    TaskPlan,
)
from backend.app.repositories.results import ResultsRepository
from backend.app.services.results import VerifiedResult


@pytest.fixture
def accepted(client, headers, quoted):
    task_id, body = quoted()
    response = client.post(
        f"/api/v1/tasks/{task_id}/confirm",
        headers=headers(key="recover"),
        json=body,
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]["order_id"]


def test_restart_before_dispatch_and_after_lost_response(accepted, engine):
    engine.dispose()
    assert accepted in get_results().pending()
    assert get_results().pending(after=accepted) == []
    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = list(workers.map(lambda _: get_results().claim(accepted), range(2)))
    assert sorted(a["action"] for a in attempts) == ["DISPATCH", "LOOKUP"]
    engine.dispose()
    recovered = get_results().claim(accepted)
    assert recovered["action"] == "LOOKUP"
    assert recovered["tx_id"] is None
    assert recovered["actor_id"] == "USR-001"
    assert recovered["key"] == "recover"
    assert recovered["snapshot"]["order_id"] == accepted
    assert recovered["snapshot"] == attempts[0]["snapshot"] == attempts[1]["snapshot"]


@pytest.fixture
def escrow(accepted):
    snap = get_results().claim(accepted)["snapshot"]
    return VerifiedResult(
        accepted,
        snap["task_id"],
        snap["plan_hash"],
        snap["total_amount"],
        "ESCROW",
        "VALID",
        "tx-escrow",
    )


def test_escrow_uncertain_and_duplicate_results(escrow, engine):
    results = get_results()
    unknown = replace(escrow, validation_status="UNKNOWN")
    assert not results.apply(unknown)
    assert results.claim(escrow.order_id)["tx_id"] == escrow.tx_id
    with pytest.raises(Error):
        results.apply(replace(escrow, tx_id="other"))
    with pytest.raises(Error):
        results.apply(replace(escrow, plan_hash="mismatch"))
    assert results.apply(escrow)
    assert not results.apply(unknown)
    assert not results.apply(escrow)
    assert results.claim(escrow.order_id) is None
    with Session(engine) as s:
        assert s.get(Order, escrow.order_id).escrow_amount == 900
        assert s.get(Task, escrow.task_id).status == "ESCROWED"
        assert s.scalars(
            select(ExecutionLog).where(ExecutionLog.event_type == "ORDER_ESCROWED")
        ).one()
        assert s.scalars(select(PointTransaction)).one().amount == 900


def test_event_failure_rolls_back_escrow(escrow, engine, monkeypatch):
    def fail(*args):
        raise RuntimeError("写入事件失败")

    monkeypatch.setattr(ResultsRepository, "event", fail)
    with pytest.raises(RuntimeError):
        get_results().apply(escrow)
    with Session(engine) as s:
        assert s.get(Order, escrow.order_id).status == "CONFIRMING"
        assert s.get(Task, escrow.task_id).status == "CONFIRMING"
        assert not s.scalar(select(PointTransaction))
    assert get_results().claim(escrow.order_id)["tx_id"] is None


def test_invalid_requires_absence_of_valid_order(escrow, engine, client, headers):
    invalid = replace(escrow, validation_status="INVALID")
    results = get_results()
    assert not results.apply(invalid)
    assert results.claim(escrow.order_id)["action"] == "LOOKUP"
    final = replace(invalid, no_valid_order=True)
    assert results.apply(final)
    assert not results.apply(final)
    with Session(engine) as s:
        order = s.get(Order, escrow.order_id)
        assert order.status == "INVALID"
        assert s.get(TaskPlan, order.plan_id).status == "SUPERSEDED"
        assert s.get(Task, escrow.task_id).status == "PLANNING"
        assert not s.scalar(select(PointTransaction))
    response = client.post(
        f"/api/v1/tasks/{escrow.task_id}/plan", headers=headers(), json={"revision": 1}
    )
    assert response.status_code == 202, response.text


def test_settlement_reuses_last_vote_and_groups_locked_prices(escrow, engine):
    results = get_results()
    settlement = replace(
        escrow,
        action="SETTLE",
        tx_id="last-vote",
        distributions={"ORG-002": 300, "ORG-003": 600},
    )
    with pytest.raises(Error):
        results.apply(settlement)
    assert results.apply(escrow)
    assert not results.apply(replace(settlement, validation_status="UNKNOWN"))
    with pytest.raises(Error):
        results.apply(replace(settlement, distributions={"ORG-002": 900}))
    with Session(engine) as s, s.begin():
        s.add(
            Review(
                review_id="review-1",
                order_id=escrow.order_id,
                round=1,
                manifest=[],
                artifact_manifest_hash="c" * 64,
                status="APPROVED",
            )
        )
        s.add(
            BlockchainTransaction(
                id="vote",
                tx_id=settlement.tx_id,
                tx_type="SubmitVote",
                business_id="review-1",
                status="VALID",
                request_id="vote-request",
                request_hash="a" * 64,
                payload={"vote": "APPROVE"},
            )
        )
    assert results.apply(settlement)
    assert not results.apply(settlement)
    with Session(engine) as s:
        order = s.get(Order, escrow.order_id)
        assert (order.status, order.escrow_amount, order.total_amount) == (
            "SETTLED",
            0,
            900,
        )
        assert s.get(Task, escrow.task_id).status == "COMPLETED"
        assert s.get(BlockchainTransaction, "vote").payload == {"vote": "APPROVE"}
        points = s.scalars(
            select(PointTransaction).where(PointTransaction.tx_id == settlement.tx_id)
        )
        assert sorted((x.type, x.wallet_id, x.amount) for x in points) == [
            ("INCOME", "ORG-002", 300),
            ("INCOME", "ORG-003", 600),
            ("PAYMENT", "USR-001", 900),
        ]


@pytest.mark.parametrize("reason", ["EXECUTION_FAILED", "REVIEW_REJECTED"])
def test_verified_full_refund_excludes_settlement(
    reason, escrow, engine, client, headers
):
    results = get_results()
    assert results.apply(escrow)
    refund = replace(escrow, action="REFUND", tx_id="tx-refund", refund_reason=reason)
    with pytest.raises(Error):
        results.apply(replace(refund, refund_reason="TIMEOUT"))
    assert not results.apply(replace(refund, validation_status="INVALID"))
    assert results.apply(refund)
    assert not results.apply(refund)
    with pytest.raises(Error):
        results.apply(
            replace(
                escrow,
                action="SETTLE",
                tx_id="too-late",
                distributions={"ORG-002": 300, "ORG-003": 600},
            )
        )
    response = client.get(
        f"/api/v1/orders/{escrow.order_id}", headers=headers()
    ).json()["data"]
    assert (
        response["status"],
        response["total_amount"],
        response["escrow_amount"],
    ) == ("REFUNDED", 900, 0)
    assert (response["refund_reason"], response["refund_tx_id"]) == (
        reason,
        "tx-refund",
    )
    with Session(engine) as s:
        assert s.get(Task, escrow.task_id).status == "REFUNDED"
        assert (
            s.scalars(select(PointTransaction).where(PointTransaction.type == "REFUND"))
            .one()
            .amount
            == 900
        )
        assert s.scalars(
            select(ExecutionLog).where(ExecutionLog.event_type == "ORDER_REFUNDED")
        ).one()


def test_new_process_recovers_without_resubmitting(accepted):
    """第一次启动认领未发送订单；模拟发出但未取得回执就退出。"""
    import json
    import subprocess
    import sys

    worker = """
import json, sys
from backend.app.core.wiring import get_results
service = get_results()
assert sys.argv[1] in service.pending()
print(json.dumps(service.claim(sys.argv[1])))
"""

    def restart():
        result = subprocess.run(
            [sys.executable, "-c", worker, accepted],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return json.loads(result.stdout)

    first = restart()
    assert first["action"] == "DISPATCH"
    assert first["snapshot"]["order_id"] == accepted
    assert restart() == {**first, "action": "LOOKUP"}
