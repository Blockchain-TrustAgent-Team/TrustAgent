import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from backend.app.api.router import reject_duplicate_idempotency_key
from backend.app.domain.common import Error
from backend.app.models import BlockchainTransaction, IdempotencyRequest, Order, Task


def test_invalid_key_rejected_before_confirm(
    client, headers, quoted, availability, engine
):
    task_id, body = quoted()
    url = f"/api/v1/tasks/{task_id}/confirm"
    auth = headers()
    for key in ("", "order:1", "_bad", "-bad", ".bad", "a b", "a" * 129):
        response = client.post(url, headers={**auth, "Idempotency-Key": key}, json=body)
        assert response.status_code == 422, key
        assert response.json()["code"] == 9002

    availability.verify.assert_not_called()
    with Session(engine) as db:
        assert db.get(Task, task_id).status == "QUOTED"
        assert db.scalar(select(Order.order_id)) is None
        assert db.scalar(select(BlockchainTransaction.id)) is None
        claims = select(IdempotencyRequest.id).filter_by(operation="task.confirm")
        assert db.scalar(claims) is None


@pytest.mark.parametrize("key", ["1", "Order.A_1-2", "a" * 128])
def test_confirm_preserves_key_on_replay(
    client, headers, quoted, availability, engine, key
):
    task_id, body = quoted()
    url = f"/api/v1/tasks/{task_id}/confirm"
    auth = headers(key=key)
    initial = client.post(url, headers=auth, json=body)
    repeat = client.post(url, headers={**auth, "X-Request-ID": "retry"}, json=body)
    assert initial.status_code == repeat.status_code == 202
    assert initial.json()["data"] == repeat.json()["data"]
    availability.verify.assert_called_once()
    with Session(engine) as db:
        claims = select(IdempotencyRequest).filter_by(operation="task.confirm")
        assert db.scalars(claims).one().idempotency_key == key
        assert db.scalars(select(BlockchainTransaction)).one().payload["key"] == key


@pytest.mark.parametrize("second", ["order-1", "order-2"])
def test_duplicate_key_rejected_before_confirm(
    client, headers, quoted, availability, engine, second
):
    task_id, body = quoted()
    url = f"/api/v1/tasks/{task_id}/confirm"
    auth = headers(key="order-1")
    repeated = [*auth.items(), ("idempotency-key", second), ("X-Request-ID", "req-1")]
    response = client.post(url, headers=repeated, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == 4000
    assert response.json()["request_id"] == response.headers["X-Request-ID"] == "req-1"
    availability.verify.assert_not_called()
    with Session(engine) as db:
        assert db.get(Task, task_id).status == "QUOTED"
        assert db.scalar(select(Order.order_id)) is None
        assert db.scalar(select(BlockchainTransaction.id)) is None
        assert db.scalar(
            select(IdempotencyRequest.id).filter_by(operation="task.confirm")
        ) is None

    # 去掉重复头后原键仍可正常提交，后续单头重放只受理一次。
    first = client.post(url, headers=auth, json=body)
    replay = client.post(url, headers=auth, json=body)
    assert first.status_code == replay.status_code == 202
    assert first.json()["data"] == replay.json()["data"]
    availability.verify.assert_called_once()


def test_duplicate_key_with_original_header_casing():
    # TestClient 会统一小写，这里保留 ASGI 请求头原始大小写。
    connection = HTTPConnection(
        {
            "type": "http",
            "method": "PATCH",
            "headers": [
                (b"Idempotency-Key", b"price-1"),
                (b"idempotency-key", b"price-2"),
            ],
        }
    )
    with pytest.raises(Error) as exc:
        asyncio.run(reject_duplicate_idempotency_key(connection))
    assert (exc.value.status, exc.value.code) == (400, 4000)
