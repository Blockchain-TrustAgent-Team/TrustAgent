import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.common import Error
from backend.app.models import (
    BlockchainTransaction,
    File,
    IdempotencyRequest,
    Task,
    TaskPlan,
)
from backend.app.repositories.tasks import TasksRepository

URL = "/api/v1/tasks"


def payload(*files):
    body = json.loads(
        Path("docs/examples/create_task_request.json").read_text(encoding="utf-8")
    )
    body["input_files"] = [{"file_id": file} for file in files]
    return body


def test_binding_rolls_back_with_task(client, headers, engine, monkeypatch):
    auth = headers(key="retry-after-file-integration")
    body = payload("FIL-001")

    def fail_after_binding(repo, task_id, lock=False):
        assert repo.session.get(File, "FIL-001").task_id == task_id
        raise Error(503, "模拟绑定后读取任务失败", 9001)

    with monkeypatch.context() as patch:
        patch.setattr(TasksRepository, "get", fail_after_binding)
        response = client.post(URL, headers=auth, json=body)
    assert response.status_code == 503
    assert response.json()["code"] == 9001
    with Session(engine) as session:
        assert session.scalar(select(Task.task_id)) is None
        assert session.get(File, "FIL-001").task_id is None
        assert session.scalar(
            select(IdempotencyRequest.id).filter_by(operation="task.create")
        ) is None
    retry = client.post(URL, headers=auth, json=body)
    assert retry.status_code == 201
    with Session(engine) as session:
        assert session.get(File, "FIL-001").task_id == retry.json()["data"]["task_id"]


def test_competing_tasks_bind_files_once(client, headers, engine):
    barrier = Barrier(2, timeout=10)

    def publish(auth, body):
        barrier.wait()
        return client.post(URL, headers=auth, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = pool.map(
            publish,
            [headers(), headers()],
            [payload("FIL-001", "FIL-002"), payload("FIL-002", "FIL-001")],
        )
        winner, loser = sorted(responses, key=lambda r: r.status_code)
    assert winner.status_code == 201
    assert loser.status_code == 409 and loser.json()["code"] == 7004
    task_id = winner.json()["data"]["task_id"]
    with Session(engine) as session:
        assert session.scalars(select(Task.task_id)).all() == [task_id]
        for file_id in ("FIL-001", "FIL-002"):
            assert session.get(File, file_id).task_id == task_id
        claims = select(IdempotencyRequest.id).filter_by(operation="task.create")
        assert len(session.scalars(claims).all()) == 1


def test_create_task(client, headers, engine):
    body = payload("FIL-002", "FIL-001")
    auth = headers()
    assert client.post(URL, headers=headers("provider2"), json=body).status_code == 403
    assert client.post(URL, headers=headers("buyer2"), json=body).status_code == 403
    assert (
        client.post(URL, headers=auth, json={**body, "user_id": "USR-002"}).status_code
        == 422
    )
    assert (
        client.post(URL, headers=auth, json=payload("FIL-001", "FIL-001")).status_code
        == 422
    )
    assert (
        client.post(
            URL, headers=auth, json=payload("FIL-001", "FIL-missing")
        ).status_code
        == 404
    )

    res = client.post(URL, headers=auth, json=body)
    assert res.status_code == 201
    task = res.json()["data"]
    assert task["user_id"] == "USR-001" and task["status"] == "DRAFT"
    assert [file["file_id"] for file in task["input_files"]] == ["FIL-002", "FIL-001"]
    assert "storage_key" not in res.text
    assert client.post(URL, headers=auth, json=body).json()["data"] == task
    assert client.post(URL, headers=auth, json=payload("FIL-001")).status_code == 409
    assert client.post(URL, headers=headers(), json=body).status_code == 409
    with Session(engine) as session:
        assert session.scalars(select(Task.task_id)).all() == [task["task_id"]]
        assert session.get(File, "FIL-001").task_id == task["task_id"]


def test_task_query_order_and_access(client, headers, engine):
    body = payload("FIL-002", "FIL-001")
    auth = headers()
    task = client.post(URL, headers=auth, json=body).json()["data"]
    path = f"{URL}/{task['task_id']}"
    engine.dispose()
    assert client.get(path, headers=auth).json()["data"] == task
    assert client.get(path, headers=headers("buyer2")).status_code == 403
    assert client.get(URL, headers=headers("buyer2")).json()["data"]["items"] == []


def test_task_cursor(client, headers):
    for fid in ("FIL-001", "FIL-002"):
        assert client.post(URL, headers=headers(), json=payload(fid)).status_code == 201
    auth = headers()
    first = client.get(URL, headers=auth, params={"limit": 1}).json()["data"]
    assert first["next_cursor"]
    params = {"limit": 1, "cursor": first["next_cursor"]}
    second = client.get(URL, headers=auth, params=params).json()["data"]
    assert second["next_cursor"] is None
    assert (
        first["items"] + second["items"]
        == client.get(URL, headers=auth).json()["data"]["items"]
    )
    assert client.get(URL, headers=headers("buyer2"), params=params).status_code == 422


def test_edit_quoted_task(client, headers, engine):
    task_id = client.post(URL, headers=headers(), json=payload("FIL-001")).json()[
        "data"
    ]["task_id"]
    path = f"{URL}/{task_id}"
    with Session(engine) as session, session.begin():
        session.get(Task, task_id).status = "QUOTED"
        session.add(
            TaskPlan(
                task_id=task_id,
                plan_id="PLN-001",
                version=1,
                task_revision=1,
                status="QUOTED",
                plan_hash="a" * 64,
                plan_content={},
            )
        )
    edit = {"revision": 1, "description": "仅做清洗", "requirements": ["交付清洗表"]}
    assert client.patch(path, headers=headers("buyer2"), json=edit).status_code == 403
    auth = headers()
    changed = client.patch(path, headers=auth, json=edit).json()["data"]
    assert changed["status"] == "DRAFT" and changed["revision"] == 2
    assert changed["description"] == edit["description"]
    assert client.patch(path, headers=auth, json=edit).json()["data"] == changed
    assert client.patch(path, headers=headers(), json=edit).status_code == 409
    with Session(engine) as session:
        assert session.get(TaskPlan, "PLN-001").status == "SUPERSEDED"


def test_concurrent_edits(client, headers):
    task_id = client.post(URL, headers=headers(), json=payload("FIL-001")).json()[
        "data"
    ]["task_id"]
    path = f"{URL}/{task_id}"
    barrier = Barrier(2, timeout=10)

    def edit(auth):
        barrier.wait()
        return client.patch(
            path,
            headers=auth,
            json={"revision": 1, "description": "新需求", "requirements": ["仅清洗"]},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(edit, [headers(), headers()])) == [200, 409]
    assert client.get(path, headers=headers()).json()["data"]["revision"] == 2


def test_cancel_task(client, headers, engine):
    task_id = client.post(URL, headers=headers(), json=payload("FIL-001")).json()[
        "data"
    ]["task_id"]
    path = f"{URL}/{task_id}/cancel"
    body = {"reason": "不再需要"}
    auth = headers()
    assert client.post(path, headers=headers("buyer2"), json=body).status_code == 403
    with Session(engine) as session, session.begin():
        session.add(
            BlockchainTransaction(
                id="TX-1",
                business_id=task_id,
                tx_type="CreateOrderAndEscrow",
                request_id="req-1",
                request_hash="a" * 64,
                status="UNKNOWN",
            )
        )
    assert client.post(path, headers=auth, json=body).status_code == 409
    with Session(engine) as session, session.begin():
        session.get(BlockchainTransaction, "TX-1").status = "INVALID"
    result = client.post(path, headers=auth, json=body).json()["data"]
    assert result["status"] == "CANCELLED" and result["cancel_reason"] == body["reason"]
    assert client.post(path, headers=auth, json=body).json()["data"] == result
    assert client.post(path, headers=headers(), json=body).status_code == 409
