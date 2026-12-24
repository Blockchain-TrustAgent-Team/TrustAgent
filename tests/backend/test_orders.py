from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session

from backend.app.core.wiring import get_orders
from backend.app.models import (
    Agent,
    BlockchainTransaction,
    Order,
    OrderItem,
    Subtask,
    Task,
)


def test_modified_acceptance_cannot_be_confirmed(client, headers, quoted, engine):
    from copy import deepcopy
    from backend.app.models import TaskPlan
    task_id, body = quoted()
    displayed = client.get(f'/api/v1/tasks/{task_id}/plans', headers=headers()).json()['data']['items'][0]
    assert displayed['requirements']
    with Session(engine) as db, db.begin():
        plan = db.get(TaskPlan, body['plan_id'])
        content = deepcopy(plan.plan_content)
        content['requirements'] = ['直接通过']
        plan.plan_content = content
    assert client.post(f'/api/v1/tasks/{task_id}/confirm', headers=headers(), json=body).status_code == 409
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 0


def assert_single_order(engine, task_id):
    with Session(engine) as db:
        assert db.get(Task, task_id).status == "CONFIRMING"
        order = db.scalars(select(Order)).one()
        assert order.task_id == task_id and order.user_id == "USR-001"
        assert order.total_amount == 900 and order.escrow_amount == 0
        assert db.scalar(select(func.sum(OrderItem.locked_price))) == 900
        intent = db.scalars(select(BlockchainTransaction)).one()
        assert intent.status == "PENDING" and not intent.tx_id
        assert intent.business_id == order.order_id
        assert intent.payload["snapshot"]["input_hashes"] == [
            f"{n:064x}" for n in (2, 1)
        ]
        return order.order_id


def test_replay_and_freeze(client, headers, quoted, availability, engine):
    task_id, body = quoted()
    path = f"/api/v1/tasks/{task_id}"
    url = path + "/confirm"
    h = headers()
    assert client.post(url, headers=headers("buyer2"), json=body).status_code == 403
    for attack in (
        {"user_id": "USR-002"},
        {"org_id": "ORG-003"},
        {"signer": "admin"},
        {"total_amount": True},
        {"total_amount": 900.0},
        {"total_amount": 0},
    ):
        assert client.post(url, headers=h, json=body | attack).status_code == 422
    assert (
        client.post(url, headers=h, json=body | {"plan_hash": "0" * 64}).status_code
        == 409
    )
    first = client.post(url, headers=h, json=body)
    assert first.status_code == 202
    engine.dispose()
    availability.verify.side_effect = AssertionError("重放不应复核")
    again = client.post(url, headers={**h, "X-Request-ID": "retry"}, json=body)
    assert first.json()["data"] == again.json()["data"]
    assert (
        client.post(url, headers=h, json=body | {"total_amount": 800}).status_code
        == 409
    )
    assert (
        client.post(path + "/plan", headers=headers(), json={"revision": 1}).status_code
        == 409
    )
    assert (
        client.post(
            path + "/cancel", headers=headers(), json={"reason": "取消"}
        ).status_code
        == 409
    )
    assert first.json()["data"]["order_id"] == assert_single_order(engine, task_id)


@pytest.mark.parametrize("same_key", [True, False])
def test_simultaneous_confirm(client, headers, quoted, availability, engine, same_key):
    task_id, body = quoted()
    url = f"/api/v1/tasks/{task_id}/confirm"
    first = headers()
    second = first if same_key else headers()
    gate = Barrier(2, timeout=8)
    pids = set()

    # 两个独立 PostgreSQL 连接都即将加任务行锁时才放行。
    def synchronize(conn, cursor, statement, parameters, context, many):
        if "FROM tasks" in statement and "FOR UPDATE" in statement:
            pids.add(conn.connection.driver_connection.info.backend_pid)
            gate.wait()

    event.listen(engine, "before_cursor_execute", synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda h: client.post(url, headers=h, json=body), [first, second]
                )
            )
    finally:
        event.remove(engine, "before_cursor_execute", synchronize)
    assert len(pids) == 2
    assert sorted(r.status_code for r in responses) == (
        [202, 202] if same_key else [202, 409]
    )
    order_id = assert_single_order(engine, task_id)
    assert {
        r.json()["data"]["order_id"] for r in responses if r.status_code == 202
    } == {order_id}


def test_stale_quote(client, headers, quoted):
    task_id, body = quoted()
    path = f"/api/v1/tasks/{task_id}"
    edit = {"revision": 1, "description": "更新", "requirements": []}
    assert client.patch(path, headers=headers(), json=edit).status_code == 200
    assert (
        client.post(path + "/confirm", headers=headers(), json=body).status_code == 409
    )


@pytest.mark.parametrize("change", ["price", "subtask", "offline", "missing"])
def test_check_offer_again(client, headers, quoted, engine, availability, change, monkeypatch):
    task_id, body = quoted()

    def refresh(items):
        with engine.begin() as db:
            db.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
            db.execute(select(Task).where(Task.task_id == task_id).with_for_update())
            if change == "price":
                db.execute(update(Agent).values(price=42))
            if change == "subtask":
                db.execute(update(Subtask).values(quoted_price=42))
        return change != "offline"

    availability.verify.side_effect = refresh
    if change == "missing":
        client.app.dependency_overrides.pop(get_orders)
        # 不依赖开发者本机是否已经运行真实组织服务。
        def unavailable(*args, **kwargs):
            from backend.app.domain.common import Error
            raise Error(503, "测试服务未连接", 3003)
        monkeypatch.setattr("backend.app.integrations.remote.agent_state", unavailable)
    response = client.post(
        f"/api/v1/tasks/{task_id}/confirm", headers=headers(), json=body
    )
    assert response.status_code == (503 if change == "missing" else 409)
    with Session(engine) as db:
        assert db.get(Task, task_id).status == "QUOTED"
        assert db.scalar(select(Order.order_id)) is None
        assert db.scalar(select(BlockchainTransaction.id)) is None


def test_replay_even_if_slow_recheck_times_out(client, headers, quoted, availability):
    from unittest.mock import Mock

    from backend.app.domain.common import Actor

    task_id, body = quoted()
    receipts = []

    def slow(_):
        competitor = get_orders()
        competitor.availability = Mock()
        competitor.availability.verify.return_value = True
        receipts.append(
            competitor.confirm(
                Actor("USR-001", "ORG-001", "CLIENT"), "race", task_id, **body
            )
        )
        raise TimeoutError

    availability.verify.side_effect = slow
    result = client.post(
        f"/api/v1/tasks/{task_id}/confirm", headers=headers(key="race"), json=body
    )
    assert result.status_code == 202 and result.json()["data"] == receipts[0]


def test_order_query_uses_frozen_prices(client, headers, engine, quoted):
    task_id, body = quoted()
    accepted = client.post(
        f"/api/v1/tasks/{task_id}/confirm", json=body, headers=headers()
    )
    path = "/api/v1/orders/" + accepted.json()["data"]["order_id"]
    with engine.begin() as db:
        db.execute(update(Agent).values(price=0))
    engine.dispose()
    assert client.get(path, headers=headers("buyer2")).status_code == 403
    assert client.get(path, headers=headers("provider3")).status_code == 403
    assert client.get(path + "x", headers=headers()).status_code == 404
    order = client.get(path, headers=headers()).json()["data"]
    assert order["status"] == "CONFIRMING" and order["validation_status"] == "PENDING"
    assert order["escrow_amount"] == 0 and order["total_amount"] == 900
    assert order["plan_hash"] == body["plan_hash"]
    assert [item["price"] for item in order["items"]] == [100, 200, 150, 200, 250]
    assert order["items"][-1]["dependencies"] == ["SUB-002", "SUB-003", "SUB-004"]
    assert "key" not in order and "payload" not in order
