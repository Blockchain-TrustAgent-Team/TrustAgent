import json
from pathlib import Path

import pytest

from backend.app.core.wiring import get_plans
from backend.app.domain.common import Error
from backend.app.domain.plans import snapshot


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


def test_hashes_match_examples():
    task, plan, order = example("task"), example("plan"), example("order")
    signed = snapshot(task, plan["plan_id"], plan["subtasks"])
    assert signed == {k: order[k] for k in signed}
    assert [item["price"] for item in signed["items"]] == [100, 200, 150, 200, 250]
    assert signed["total_amount"] == 900
    assert example("confirm_order_request") == {
        k: signed[k] for k in ("plan_id", "total_amount", "plan_hash")
    }


@pytest.fixture
def planning(client, headers, task_path):
    response = client.post(task_path + "/plan", headers=headers(), json={"revision": 1})
    data = response.json()["data"]
    parts = example("plan")["subtasks"]
    # 仓库样例省略执行要求，实际回传必须由规划方补全。
    for part in parts:
        part["description"] = "执行" + part["name"]
    return data["task_id"], data["plan_id"], 1, parts


def test_save_and_supersede(client, headers, task_path, planning):
    plans = get_plans()
    result = plans.save(*planning, total_amount=900)
    assert result["status"] == "QUOTED"
    assert plans.save(*planning)["plan_hash"] == result["plan_hash"]
    edit = {"description": "重新统计", "requirements": ["清洗"], "revision": 1}
    assert client.patch(task_path, headers=headers(), json=edit).status_code == 200
    with pytest.raises(Error) as error:
        plans.save(*planning)
    assert error.value.status == 409


@pytest.mark.parametrize(
    "changes",
    [
        {"price": True},
        {"price": 101},
        {"description": ""},
        {"agent_id": "AGT-002"},
        {"org_id": "ORG-003"},
        {"dependencies": ["SUB-005"]},
        {"dependencies": ["SUB-999"]},
        {"subtask_id": "SUB-002"},
        {"accepted": False, "price": None},
    ],
)
def test_bad_plan_is_not_saved(planning, changes):
    plans = get_plans()
    parts = planning[-1]
    original = parts[0]
    parts[0] = {**original, **changes}
    with pytest.raises(Error):
        plans.save(*planning)
    parts[0] = original
    assert plans.save(*planning)["status"] == "QUOTED"


def test_check_claimed_totals_and_hash(planning):
    plans = get_plans()
    for invalid in ({"total_amount": 899}, {"plan_hash": "0" * 64}):
        with pytest.raises(Error) as error:
            plans.save(*planning, **invalid)
        assert error.value.status == 422


def test_rejection_returns_to_draft(planning, client, headers, task_path):
    planning[-1][0].update(accepted=False, price=None, reason="服务繁忙")
    draft = get_plans().save(*planning)
    assert draft["status"] == "DRAFT" and draft["plan_hash"] is None
    assert draft["total_amount"] == 0
    assert client.get(task_path, headers=headers()).json()["data"]["status"] == "DRAFT"


def test_plan_history_and_current_subtasks(planning, client, headers, task_path):
    get_plans().save(*planning)
    plans, subtasks = task_path + "/plans", task_path + "/subtasks"
    for path in (plans, subtasks):
        assert client.get(path, headers=headers("buyer2")).status_code == 403
        assert (
            client.get(path, headers=headers(), params={"cursor": "bad"}).status_code
            == 422
        )
    current = client.get(subtasks, headers=headers(), params={"limit": 2}).json()[
        "data"
    ]
    assert [p["price"] for p in current["items"]] == [100, 200]
    rest = client.get(
        subtasks, headers=headers(), params={"cursor": current["next_cursor"]}
    ).json()["data"]
    assert rest["items"][0]["dependencies"] == ["SUB-002"]
    assert rest["items"][0]["status"] == "ACCEPTED"
    assert rest["next_cursor"] is None

    issued = client.post(
        task_path + "/plan", headers=headers(), json={"revision": 1}
    ).json()["data"]
    assert client.get(subtasks, headers=headers()).json()["data"]["items"] == []
    latest = client.get(plans, headers=headers(), params={"limit": 1}).json()["data"]
    assert latest["items"][0]["plan_id"] == issued["plan_id"]
    old = client.get(
        plans, headers=headers(), params={"cursor": latest["next_cursor"]}
    ).json()["data"]
    assert old["items"][0]["status"] == "SUPERSEDED"
    assert old["items"][0]["total_amount"] == 900
    assert old["items"][0]["plan_id"] == planning[1]
    assert old["next_cursor"] is None


def test_rejection_visible(planning, client, headers, task_path):
    planning[-1][0].update(accepted=False, price=None, reason="服务繁忙")
    get_plans().save(*planning)
    parts = client.get(task_path + "/subtasks", headers=headers()).json()["data"][
        "items"
    ]
    assert parts[0]["status"] == "REJECTED" and parts[0]["reason"] == "服务繁忙"


def test_cancel_before_escrow_rejects_late_plan(client, headers, planning, task_path):
    cancel = client.post(
        task_path + "/cancel", headers=headers(), json={"reason": "停止等待规划"}
    )
    assert cancel.status_code == 200 and cancel.json()["data"]["status"] == "CANCELLED"
    with pytest.raises(Error) as error:
        get_plans().save(*planning)
    assert error.value.status == 409
