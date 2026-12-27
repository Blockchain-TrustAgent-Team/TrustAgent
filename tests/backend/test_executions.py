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
    late = start_event.model_copy(update={"event_id": "EVT-late-failure", "event_type": "AGENT_FAILED",
                                         "payload": {**start_event.payload, "failure_tx_id": "tx-failed"}})
    assert service.apply_event(late, "late-failure") == {"event_id": late.event_id, "seq": failure["seq"]}
    assert service.apply_event(late, "late-alias")["seq"] == failure["seq"]
    changed = late.model_copy(update={"event_id": "EVT-wrong-failure", "payload": {**late.payload, "failure_tx_id": "tx-other"}})
    with pytest.raises(Error):
        service.apply_event(changed, "wrong-failure")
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


@pytest.mark.parametrize('refund_first', [True, False])
@pytest.mark.parametrize('mode', ['event', 'recovery', 'worker'])
def test_second_failure_and_refund_sync_in_either_order(start_event, engine, monkeypatch, refund_first, mode):
    from backend.app.integrations import ai, chain, recovery, remote, worker
    from backend.app.models import PointTransaction, TaskPlan

    service = get_executions()
    service.apply_event(start_event, 'first-start')
    with Session(engine) as db, db.begin():
        db.add(BlockchainTransaction(id='BTX-first-failure', business_id=start_event.execution_id,
            tx_type='RecordFailure', tx_id='tx-first-failure', request_id='REQ-first-failure',
            request_hash='a'*64, status='VALID'))
    service.recover_terminal(start_event.task_id, start_event.execution_id,
                             {'status':'FAILED','failure_tx_id':'tx-first-failure'})
    retry = start_event.model_copy(update={'event_id':'EVT-second-start','execution_id':'EXE-second',
                                          'payload':{**start_event.payload,'attempt':2}})
    service.apply_event(retry, 'second-start')
    with Session(engine) as db:
        order = db.get(Order, db.get(Execution, retry.execution_id).order_id)
        refund = VerifiedResult(order.order_id, order.task_id, db.get(TaskPlan, order.plan_id).plan_hash, order.total_amount,
                                'REFUND','VALID','tx-second-failure', refund_reason='EXECUTION_FAILED')
        fields = dict(order_id=order.order_id, execution_id=retry.execution_id,
                      subtask_id=retry.payload['subtask_id'], round=retry.payload['round'], attempt=2)
    failed = retry.model_copy(update={'event_id':'EVT-second-failed','event_type':'AGENT_FAILED',
                                      'payload':{**retry.payload,'failure_tx_id':'tx-second-failure'}})
    monkeypatch.setattr(remote, 'call', lambda *args, **kwargs: {**fields,'tx_id':'tx-second-failure'})
    monkeypatch.setattr(remote, 'verify_tx', lambda tx: dict(tx_id=tx, validation_status='VALID',
                        tx_type='RecordFailure', business_id=retry.execution_id))
    if refund_first:
        assert get_results().apply(refund)
        # 退款先到也不允许任意终态事件修改执行。
        wrong = failed.model_copy(update={'event_id':'EVT-wrong-failed',
                                          'payload':{**failed.payload,'failure_tx_id':'tx-wrong'}})
        with pytest.raises(Error):
            service.apply_event(wrong, 'wrong-second-failure')
    if mode == 'event':
        chain.verify_failure(failed)
        service.apply_event(failed, 'second-failure')
    else:
        monkeypatch.setattr(remote, 'query_execution', lambda *args: dict(execution_id=retry.execution_id,
                            status='FAILED', failure_tx_id='tx-second-failure'))
        if mode == 'worker':
            monkeypatch.setattr(ai, 'sync_agent', lambda *args: None)
            monkeypatch.setattr(chain, 'reconcile_terminal', lambda *args: False)
            worker.run_once()
        else:
            recovery.recover_execution(retry.execution_id)
    if not refund_first:
        assert get_results().apply(refund)
    # 同一链上交易同时承担失败记录和退款，只允许一条退款流水。
    chain.verify_failure(failed)
    service.apply_event(failed, 'second-failure')
    recovery.recover_execution(retry.execution_id)
    assert not get_results().apply(refund)
    with Session(engine) as db:
        if refund_first:
            from backend.app.domain.common import digest
            tx = db.scalar(select(BlockchainTransaction).filter_by(tx_id='tx-second-failure'))
            assert tx.request_hash == digest(tx.payload)  # 保留先登记的退款原始载荷及摘要。
        assert db.get(Order, refund.order_id).status == db.get(Task, refund.task_id).status == 'REFUNDED'
        assert db.get(Execution, retry.execution_id).status == 'FAILED'
        assert db.get(Execution, retry.payload['parent_execution_id']).status == 'FAILED'
        assert db.get(Subtask, retry.payload['subtask_id']).status == 'FAILED'
        assert db.scalar(select(func.count()).select_from(PointTransaction).filter_by(
            order_id=refund.order_id, type='REFUND')) == 1
        assert db.scalar(select(func.count()).select_from(ExecutionLog).filter_by(
            execution_id=retry.execution_id, event_type='AGENT_FAILED')) == 1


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


@pytest.mark.parametrize("lookup", ["missing", "accepted", "unknown"])
def test_pending_root_recovers_original_dispatch(escrowed, engine, monkeypatch, lookup):
    from copy import deepcopy
    from backend.app.integrations import ai, recovery, remote
    calls = []

    def call(service, path, *, body=None, key=None, **kwargs):
        if body is None:
            if lookup == "missing":
                raise Error(404, "未受理")
            if lookup == "unknown":
                raise Error(503, "查询超时")
            return dict(execution_id=path.rsplit("/", 1)[1], status="PENDING")
        calls.append((path, deepcopy(body), key))
        if len(calls) == 1:
            raise Error(503, "派发响应丢失")
        return dict(execution_id=body["execution_id"], status="PENDING")

    monkeypatch.setattr(remote, "call", call)
    with pytest.raises(Error):
        ai.start_execution(escrowed.order_id)
    from ai.orchestrator.models import ExecuteRequest
    assert ExecuteRequest.model_validate(calls[0][1]).order_id == escrowed.order_id
    with Session(engine) as db:
        eid = db.scalar(select(Execution.execution_id))
    if lookup == "unknown":
        with pytest.raises(Error):
            recovery.recover_execution(eid)
    else:
        recovery.recover_execution(eid)
    assert len(calls) == (2 if lookup == "missing" else 1)
    if lookup == "missing":
        assert calls[0] == calls[1]
    with Session(engine) as db:
        assert len(list(db.scalars(select(Execution)))) == 1
        assert db.get(Execution, eid).status == ("PENDING" if lookup == "unknown" else "RUNNING")


def test_wallet_lists_are_scoped_and_confirmed(escrowed, client, headers, engine):
    from backend.app.models import PointTransaction
    path = "/api/v1/wallet/"
    own = client.get(path + "transactions", headers=headers()).json()["data"]
    assert len(own["items"]) == 1 and own["items"][0]["type"] == "ESCROW"
    assert own["items"][0]["amount"] == 900
    for user in ("buyer2", "provider2", "provider3"):
        assert client.get(path + "transactions", headers=headers(user)).json()["data"]["items"] == []
        assert client.get(path + "escrows", headers=headers(user)).json()["data"]["items"] == []
    assert client.get(path + "escrows", headers=headers()).json()["data"]["items"][0]["order_id"] == escrowed.order_id
    assert client.get(path + "transactions", headers=headers("supervisor")).status_code == 403
    with Session(engine) as db, db.begin():
        db.add(PointTransaction(id="PTX-org2", order_id=escrowed.order_id, wallet_id="ORG-002", type="INCOME", amount=300, tx_id="tx-1"))
        db.add(PointTransaction(id="PTX-unconfirmed", order_id=escrowed.order_id, wallet_id="USR-001", type="REFUND", amount=900, tx_id="unknown"))
    assert len(client.get(path + "transactions", headers=headers()).json()["data"]["items"]) == 1
    income = client.get(path + "transactions", headers=headers("provider2")).json()["data"]
    assert [x["amount"] for x in income["items"]] == [300]
    assert client.get(path + "transactions?limit=1", headers=headers("provider3")).json()["data"]["items"] == []


@pytest.mark.parametrize('same_time', [False, True])
def test_reviews_order_by_time_with_consistent_pagination(escrowed, engine, client, headers, same_time):
    from datetime import datetime, timedelta, timezone
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with Session(engine) as db, db.begin():
        db.add_all([
            Review(review_id='REV-Z-old', order_id=escrowed.order_id, round=1,
                   status='DISPUTED', manifest=[], artifact_manifest_hash='a'*64, created_at=old),
            Review(review_id='REV-A-new', order_id=escrowed.order_id, round=2,
                   status='APPROVED', manifest=[], artifact_manifest_hash='b'*64,
                   created_at=old if same_time else old+timedelta(days=1)),
        ])
    expected = ['REV-Z-old','REV-A-new'] if same_time else ['REV-A-new','REV-Z-old']
    url='/api/v1/reviews'
    first=client.get(url, params={'limit':1}, headers=headers()).json()['data']
    assert [r['review_id'] for r in first['items']] == expected[:1]
    assert first['next_cursor'] == expected[0]
    second=client.get(url, params={'limit':1,'cursor':first['next_cursor']}, headers=headers()).json()['data']
    assert [r['review_id'] for r in second['items']] == expected[1:]
    assert second['next_cursor'] is None
    assert client.get(url, params={'cursor':expected[0]}, headers=headers('buyer2')).status_code == 422
    assert client.get(url, params={'cursor':'REV-missing'}, headers=headers()).status_code == 422


def test_supervisor_has_review_context_without_general_task_access(start_event, engine, client, headers, monkeypatch):
    from backend.app.integrations import storage
    from backend.app.models import Artifact, File, ReviewVote
    service = get_executions()
    service.apply_event(start_event, "start")
    with Session(engine) as db, db.begin():
        ex = db.get(Execution, start_event.execution_id)
        db.add(File(file_id="FIL-delivery", owner_id="USR-001", task_id=start_event.task_id,
                    filename="chart.png", storage_key="chart", size_bytes=5, mime_type="image/png", sha256="c"*64))
        db.flush()
        db.add(Artifact(id="AV-context", artifact_id="ART-context", task_id=start_event.task_id,
                        execution_id=ex.execution_id, file_id="FIL-delivery", kind="chart", version=1))
        db.add(Review(review_id="REV-context", order_id=ex.order_id, round=1, status="OPEN",
                      manifest=[dict(artifact_id="ART-context", version=1, sha256="c"*64)], artifact_manifest_hash="b"*64))
        oid = ex.order_id
    path = "/api/v1/reviews/REV-context"
    h = headers("supervisor")
    assert client.get(path + "/context", headers=h).status_code == 403
    with Session(engine) as db, db.begin():
        db.get(Review, "REV-context").status = "DISPUTED"
    context = client.get(path + "/context", headers=h)
    assert context.status_code == 200, context.text
    assert context.json()["data"]["order"]["order_id"] == oid
    assert [f["file_id"] for f in context.json()["data"]["artifacts"]] == ["FIL-delivery"]
    assert client.get("/api/v1/orders/" + oid, headers=h).status_code == 403
    assert client.get("/api/v1/tasks/" + start_event.task_id, headers=h).status_code == 403
    assert client.get("/api/v1/files/FIL-001/download", headers=h).status_code == 403
    monkeypatch.setattr(storage, "read", lambda *args: b"proof")
    assert client.get("/api/v1/files/FIL-delivery/download", headers=h).status_code == 200
    from backend.app.integrations import chain
    monkeypatch.setattr(chain, "verify_delivery", lambda **kwargs: dict(sha256="c"*64, tx_id="tx-evidence"))
    verified = client.post("/api/v1/evidence/verify", headers=h, files={"file": ("chart.png", b"proof")},
                           data=dict(artifact_id="ART-context", version="1"))
    assert verified.status_code == 200, verified.text
    assert client.get(path + "/context", headers=headers("buyer2")).status_code == 403
    with Session(engine) as db, db.begin():
        db.get(Review, "REV-context").status = "APPROVED"
        db.add(ReviewVote(vote_id="VOT-supervisor", review_id="REV-context", voter_id="USR-005",
                          role="SUPERVISOR", decision="APPROVE", tx_id="tx-supervisor"))
    assert client.get(path + "/context", headers=h).status_code == 200
    assert client.get("/api/v1/reviews", headers=h).json()["data"]["items"][0]["review_id"] == "REV-context"


def test_supervisor_can_read_dispute_history_but_not_vote_on_old_round(start_event, engine, client, headers, monkeypatch):
    from backend.app.integrations import storage
    from backend.app.models import Artifact, File, ReviewVote
    get_executions().apply_event(start_event, 'start')
    with Session(engine) as db, db.begin():
        ex = db.get(Execution, start_event.execution_id)
        for version in (1, 2, 3):
            db.add(File(file_id=f'FIL-history-{version}', owner_id='USR-001', task_id=start_event.task_id,
                filename=f'cleaned-v{version}.csv', storage_key=f'history-{version}', size_bytes=5,
                mime_type='text/csv', sha256=str(version)*64))
        db.flush()
        for version in (1, 2, 3):
            db.add(Artifact(id=f'AV-history-{version}', artifact_id='ART-history', task_id=start_event.task_id,
                execution_id=ex.execution_id, file_id=f'FIL-history-{version}', kind='cleaned_table', version=version))
        for number, status in ((1, 'REJECTED'), (2, 'DISPUTED')):
            db.add(Review(review_id=f'REV-history-{number}', order_id=ex.order_id, round=number,
                review_policy='BUYER_V1', status=status, manifest=[dict(artifact_id='ART-history',
                    version=number, sha256=str(number)*64)], artifact_manifest_hash=str(number)*64))
        db.flush()
        for number, comment in ((1, '首轮清洗结果有问题'), (2, '重做后仍有争议')):
            db.add(ReviewVote(vote_id=f'VOT-history-{number}', review_id=f'REV-history-{number}',
                voter_id='USR-001', role='CLIENT', decision='REJECT', comment=comment,
                rejected_artifact_ids=['ART-history'], tx_id=f'tx-history-{number}'))
    h = headers('supervisor')
    base = '/api/v1/reviews/'
    response = client.get(base + 'REV-history-2/context', headers=h)
    assert response.status_code == 200, response.text
    history = response.json()['data']['history']
    assert [r['round'] for r in history] == [1, 2]
    assert [r['votes'][0]['comment'] for r in history] == ['首轮清洗结果有问题', '重做后仍有争议']
    assert [r['artifacts'][0]['version'] for r in history] == [1, 2]
    assert history[0]['votes'][0]['rejected_artifact_ids'] == ['ART-history']
    assert client.get(base + 'REV-history-1', headers=h).status_code == 200
    monkeypatch.setattr(storage, 'read', lambda *args: b'proof')
    assert client.get('/api/v1/files/FIL-history-1/download', headers=h).status_code == 200
    assert client.get('/api/v1/files/FIL-history-3/download', headers=h).status_code == 403
    assert client.get('/api/v1/files/FIL-001/download', headers=h).status_code == 403
    assert client.get(base + 'REV-history-2/context', headers=headers('buyer2')).status_code == 403
    old_vote = dict(round=1, artifact_manifest_hash='1'*64, decision='APPROVE', comment='不能裁决旧轮次')
    assert client.post(base + 'REV-history-1/votes', json=old_vote, headers=headers('supervisor')).status_code == 403
    # 没有争议或本人裁决记录时，不能继续读取这笔订单的历史。
    with Session(engine) as db, db.begin():
        db.get(Review, 'REV-history-2').status = 'APPROVED'
    assert client.get(base + 'REV-history-1/context', headers=h).status_code == 403
    assert client.get('/api/v1/files/FIL-history-1/download', headers=h).status_code == 403


def test_supervisor_vote_lost_response_can_replay_after_round_closed(escrowed, engine, client, headers, monkeypatch):
    from backend.app.integrations import remote
    from backend.app.models import ReviewVote
    with Session(engine) as db, db.begin():
        order = db.get(Order, escrowed.order_id)
        order.status = db.get(Task, order.task_id).status = "REVIEWING"
        db.add(Review(review_id="REV-disputed", order_id=order.order_id, round=1, status="DISPUTED",
                      artifact_manifest_hash="b"*64, manifest=[]))
    calls = []

    def lost(service, path, **kwargs):
        assert kwargs["user"] == "USR-005"
        calls.append(kwargs)
        raise Error(503, "投票响应丢失")

    monkeypatch.setattr(remote, "call", lost)
    path = "/api/v1/reviews/REV-disputed/votes"
    body = dict(round=1, artifact_manifest_hash="b"*64, decision="APPROVE", comment="核验通过")
    h = headers("supervisor", key="supervisor-vote")
    assert client.post(path, headers=h, json=body).status_code == 503
    # 模拟 workflow 已通过 VALID 交易同步末票和验收终态。
    with Session(engine) as db, db.begin():
        db.get(Review, "REV-disputed").status = "APPROVED"
        db.add(ReviewVote(vote_id="VOT-final", review_id="REV-disputed", voter_id="USR-005", role="SUPERVISOR",
                          decision="APPROVE", comment="核验通过", tx_id="tx-supervisor"))
    replay = client.post(path, headers=h, json=body)
    assert replay.status_code == 202, replay.text
    assert replay.json()["data"]["tx_id"] == "tx-supervisor" and len(calls) == 1
    assert client.post(path, headers=h, json={**body, "decision": "REJECT"}).status_code == 409


@pytest.mark.parametrize("decision,terminal", [("APPROVE", "SETTLED"), ("REJECT", "REFUNDED")])
def test_workflow_free_revision_recovers_dispatch_and_finishes(start_event, engine, monkeypatch, decision, terminal):
    from copy import deepcopy
    from backend.app import workflow
    from backend.app.core.wiring import transaction
    from backend.app.domain.common import digest
    from backend.app.integrations import chain, remote
    from backend.app.models import Artifact, File, PointTransaction, ReviewVote
    root_id = start_event.payload["parent_execution_id"]
    manifest = [dict(artifact_id="ART-chart", version=1, sha256="c"*64)]
    with Session(engine) as db, db.begin():
        root = db.get(Execution, root_id)
        root.status = "COMPLETED"
        oid = root.order_id
        order = db.get(Order, oid)
        plan_id = order.plan_id
        order.status = db.get(Task, order.task_id).status = "REVIEWING"
        for sub in db.scalars(select(Subtask).filter_by(plan_id=order.plan_id)):
            sub.status = "COMPLETED"
        db.add(Execution(execution_id="EXE-chart", order_id=oid, parent_execution_id=root_id,
                         subtask_id="SUB-003", agent_id="AGT-003", round=1, attempt=1, status="COMPLETED"))
        db.add(File(file_id="FIL-chart", owner_id=order.user_id, task_id=order.task_id, filename="chart.png",
                    storage_key="chart", size_bytes=1, mime_type="image/png", sha256="c"*64))
        db.flush()
        db.add(Artifact(id="AV-chart", artifact_id="ART-chart", task_id=order.task_id,
                        execution_id="EXE-chart", file_id="FIL-chart", version=1, kind="chart"))
        db.add(Review(review_id="REV-first", order_id=oid, round=1, manifest=manifest,
                      artifact_manifest_hash=digest(manifest), status="OPEN"))
    with transaction() as u:
        chain_order = dict(u.orders.get(oid), status="REVISING")

    def votes(number, choice):
        return [dict(voter_id=voter, role=role, decision=choice, round=number, tx_id=f"tx-vote-{number}-{role}",
                     comment=None, rejected_artifact_ids=["ART-chart"] if choice == "REJECT" else None)
                for voter, role in (("USR-001", "CLIENT"), ("SVC-AI-REVIEWER", "AI_REVIEWER"))]

    ledgers = {"REV-first": dict(review_id="REV-first", order_id=oid, round=1, status="REJECTED",
                               artifact_manifest_hash=digest(manifest), votes=votes(1, "REJECT"))}
    dispatches = []
    unknown_vote = True

    def verify(tx_id):
        if unknown_vote:
            raise Error(409, "投票交易尚未确认")
        return dict(tx_id=tx_id, validation_status="VALID", block_number=5)

    def call(service, path, *, body=None, key=None, **kwargs):
        if service == "ORCHESTRATOR":
            if body is None:
                if len(dispatches) == 3:
                    return dict(execution_id=dispatches[0][2], round=2, status="COMPLETED",
                                task_id=start_event.task_id, order_id=oid, plan_id=plan_id,
                                outputs=[dict(manifest[0], version=2)])
                raise Error(404, "请求未到达调度器")
            dispatches.append((path, deepcopy(body), key))
            if len(dispatches) == 1:
                raise Error(503, "重做请求发送中断")
            if len(dispatches) == 2:
                raise Error(409, "重做受理冲突")
            return dict(execution_id=body["execution_id"], status="PENDING")
        if path == "/orders/" + oid:
            return deepcopy(chain_order)
        if path.endswith("/settlement"):
            return dict(order_id=oid, status="SETTLED", total_amount=900, settlement_tx_id="tx-final",
                        distributions=[dict(org_id="ORG-002", amount=300), dict(org_id="ORG-003", amount=600)])
        if body is not None and path.endswith("/reviews"):
            ledgers[body["review_id"]] = dict(body, order_id=oid, status="OPEN", votes=[], start_tx_id="tx-review-two")
            return dict(business_id=body["review_id"], tx_id="tx-review-two")
        if path.startswith("/reviews/"):
            return deepcopy(ledgers[path.rsplit("/", 1)[1]])
        raise AssertionError((service, path))

    monkeypatch.setattr(remote, "call", call)
    monkeypatch.setattr(remote, "verify_tx", verify)
    # UNKNOWN 票不写入，不进入重做。
    with pytest.raises(Error):
        workflow.advance_order(oid)
    with Session(engine) as db:
        assert db.get(Review, "REV-first").status == "OPEN"
        assert not list(db.scalars(select(ReviewVote)))
        assert db.get(Order, oid).status == "REVIEWING"
    unknown_vote = False
    workflow.advance_order(oid)
    workflow.sync_review("REV-first")
    with Session(engine) as db:
        assert db.get(Order, oid).status == db.get(Task, start_event.task_id).status == "REVISING"
        assert db.scalar(select(func.count()).select_from(ExecutionLog).filter_by(event_type="REVISION_REQUIRED")) == 1
    with pytest.raises(Error):
        workflow.advance_order(oid)
    with pytest.raises(Error):
        workflow.advance_order(oid)
    with transaction() as u:
        assert u.tasks.get(start_event.task_id)["revision_wait"]["code"] == "CONFLICT"
    workflow.advance_order(oid)
    assert len(dispatches) == 3 and dispatches[0] == dispatches[1] == dispatches[2]
    with Session(engine) as db, db.begin():
        second = db.scalar(select(Execution).filter_by(order_id=oid, round=2, parent_execution_id=None))
        assert "revision_wait" not in second.metrics
        assert second.metrics["rebuild"] == ["SUB-003", "SUB-005"]
        assert db.get(Subtask, "SUB-004").status == "COMPLETED"
        assert second.status == "RUNNING" and db.get(Order, oid).escrow_amount == 900
        second.status = "COMPLETED"
        for sub in db.scalars(select(Subtask)):
            sub.status = "COMPLETED"
    monkeypatch.setattr(chain, "review_manifest", lambda oid, number: [dict(manifest[0], version=2)])
    workflow.advance_order(oid)
    rid = workflow.review_id_for(oid, 2)
    with Session(engine) as db:
        assert db.get(Review, rid).round == 2
        assert db.get(Order, oid).status == "REVIEWING"
    ledgers[rid].update(status="APPROVED" if decision == "APPROVE" else "REJECTED", votes=votes(2, decision))
    chain_order.update(status=terminal, escrow_amount=0)
    if terminal == "SETTLED":
        chain_order["settlement_tx_id"] = "tx-final"
    else:
        chain_order.update(refund_tx_id="tx-final", refund_reason="REVIEW_REJECTED")
    workflow.advance_order(oid)
    workflow.advance_order(oid)
    with Session(engine) as db:
        order = db.get(Order, oid)
        assert order.status == terminal and order.escrow_amount == 0
        assert db.get(Task, start_event.task_id).status == ("COMPLETED" if terminal == "SETTLED" else "REFUNDED")
        assert len(list(db.scalars(select(Execution).filter_by(parent_execution_id=None)))) == 2
        assert db.scalar(select(func.count()).select_from(PointTransaction).filter_by(
            wallet_id="USR-001", type="PAYMENT" if terminal == "SETTLED" else "REFUND")) == 1
