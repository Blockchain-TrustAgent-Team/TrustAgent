import json
from pathlib import Path

import pytest


def example(name):
    return json.loads(Path(f"docs/examples/{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def task_path(client, headers):
    response = client.post(
        "/api/v1/tasks", headers=headers(), json=example("create_task_request")
    )
    assert response.status_code == 201
    return "/api/v1/tasks/" + response.json()["data"]["task_id"]


def test_request_plan(client, headers, task_path):
    def request(h, revision=1):
        return client.post(task_path + "/plan", headers=h, json={"revision": revision})

    assert request(headers("buyer2")).status_code == 403
    assert request(headers(), 2).status_code == 409
    h = headers()
    receipt = request(h)
    assert receipt.status_code == 202
    data = receipt.json()["data"]
    assert data["status"] == "PLANNING" and data["plan_id"].startswith("PLN-")
    assert request(h).json()["data"] == data
    assert request(h, 2).status_code == 409
    assert request(headers()).status_code == 409
