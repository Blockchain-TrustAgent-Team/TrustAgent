import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import File, Task

URL = "/api/v1/tasks"


def payload(*files):
    body = json.loads(
        Path("docs/examples/create_task_request.json").read_text(encoding="utf-8")
    )
    body["input_files"] = [{"file_id": file} for file in files]
    return body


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
