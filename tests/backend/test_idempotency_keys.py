import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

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
