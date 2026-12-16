"""独立演示 03 的真实接口与数据库，04 文件登记、报价复核和 08 规划使用测试替身。"""

import hashlib
import json
from pathlib import Path

from sqlalchemy import insert

from backend.app.core.wiring import get_plans
from backend.app.domain.common import new_id
from backend.app.models import File


def data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def example(name):
    return json.loads(Path(f"docs/examples/{name}.json").read_text(encoding="utf-8"))


def register_sample(engine, owner_id):
    """替代 04 上传入口，只登记仓库合成 CSV 的真实元数据。"""
    path = Path("datasets/sales/sales.csv")
    raw = path.read_bytes()
    file_id = new_id("FIL")
    sha256 = hashlib.sha256(raw).hexdigest()
    with engine.begin() as db:
        db.execute(
            insert(File).values(
                file_id=file_id,
                owner_id=owner_id,
                storage_key=str(path),
                filename=path.name,
                size_bytes=len(raw),
                mime_type="text/csv",
                sha256=sha256,
            )
        )
    print(f"模拟文件登记  {file_id}  {path.name}  SHA-256 {sha256}")
    return file_id, sha256


def test_demo(client, headers, engine, availability):
    profile = data(client.get("/api/v1/auth/me", headers=headers()))
    print(f"\n买家登录  {profile['user_id']}  {profile['org_id']}")
    file_id, sha256 = register_sample(engine, profile["user_id"])
    body = example("create_task_request")
    body["input_files"] = [{"file_id": file_id}]
    task = data(client.post("/api/v1/tasks", headers=headers(), json=body), 201)
    task_id = task["task_id"]
    path = f"/api/v1/tasks/{task_id}"
    print(f"发布任务  {task_id}  {task['title']}  {task['status']}")

    revision = task["revision"]
    edit = {"revision": revision, "description": "更改需求", "requirements": []}
    assert client.patch(path, headers=headers("buyer2"), json=edit).status_code == 403
    request = client.post(
        path + "/plan", headers=headers(), json={"revision": revision}
    )
    plan_id = data(request, 202)["plan_id"]

    # 用 08 规划样例模拟 04 转交，保留依赖关系并为本次规划分配新编号。
    parts = example("plan")["subtasks"]
    ids = {p["subtask_id"]: new_id("SUB") for p in parts}
    for p in parts:
        p["subtask_id"] = ids[p["subtask_id"]]
        p["dependencies"] = [ids[dep] for dep in p["dependencies"]]
        p["description"] = p["name"]
    get_plans().save(task_id, plan_id, revision, parts, total_amount=900)
    quote = data(client.get(path + "/plans", headers=headers()))["items"][0]
    assert quote["plan_id"] == plan_id and quote["status"] == "QUOTED"
    assert quote["input_files"][0]["sha256"] == sha256
    print(f"样例规划  {plan_id}  共 {quote['total_amount']} 积分")
    for part in quote["subtasks"]:
        print(f"  {part['agent_id']}  {part['name']}  {part['price']} 积分")

    confirm = path + "/confirm"
    fields = {k: quote[k] for k in ("plan_id", "plan_hash", "total_amount")}
    auth = headers()
    receipt = data(client.post(confirm, headers=auth, json=fields), 202)
    order_id = receipt["order_id"]
    order = data(client.get(f"/api/v1/orders/{order_id}", headers=headers()))
    assert order["status"] == "CONFIRMING" and order["escrow_amount"] == 0
    assert order["validation_status"] == "PENDING" and order["escrow_tx_id"] is None
    assert (
        order["input_hashes"] == [sha256] and order["plan_hash"] == quote["plan_hash"]
    )
    assert [row["price"] for row in order["items"]] == [100, 200, 150, 200, 250]
    print(
        f"模拟服务复核，订单已受理  {order_id}  {order['status']}  托管 0 积分（未接入链）"
    )

    assert data(client.post(confirm, headers=auth, json=fields), 202) == receipt
    availability.verify.assert_called_once()
    assert (
        client.post(confirm, headers=headers("buyer2"), json=fields).status_code == 403
    )
    print("同键重放返回原订单，另一位买家修改任务和确认订单均返回 403。")
