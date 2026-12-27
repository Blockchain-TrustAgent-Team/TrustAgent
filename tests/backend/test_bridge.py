"""04 平台集成。使用 03 的临时 PostgreSQL schema，外部服务均在测试中替换。"""
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.common import Actor, Error, digest
from backend.app.integrations import access, ai, chain, recovery, remote, worker
from backend.app.models import Execution, File, ExecutionLog, IdempotencyRequest, Order, Task

API = "/api/v1"
CSV = Path("datasets/sales/sales.csv").read_bytes()


@pytest.fixture
def bridge(client, headers, monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("FILE_GRANT_SECRET", uuid4().hex)
    monkeypatch.setenv("EVENT_TOKEN", "test" * 10)
    monkeypatch.setenv("BLOCKCHAIN_GATEWAY_TOKEN", uuid4().hex)
    monkeypatch.setenv("BLOCKCHAIN_GATEWAY_URL", "http://127.0.0.1:3000")
    monkeypatch.setenv("GATEWAY_USER_TOKENS", json.dumps({"USR-001": uuid4().hex}))
    return client


def data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def publish(c, headers):
    info = data(c.post(API + "/files", files={"file": ("sales.csv", CSV)}, headers=headers()), 201)
    body = json.loads(Path("docs/examples/create_task_request.json").read_text(encoding="utf8"))
    body["input_files"] = [{"file_id": info["file_id"]}]
    task = data(c.post(API + "/tasks", json=body, headers=headers()), 201)
    return info, task


def test_upload_rejects_duplicate_key_before_storing_file(bridge, headers, tmp_path):
    auth = headers(key="upload-1")
    response = bridge.post(
        API + "/files",
        files={"file": ("sales.csv", CSV)},
        headers=[*auth.items(), ("Idempotency-Key", "upload-1")],
    )
    assert response.status_code == 400 and response.json()["code"] == 4000
    assert not list(tmp_path.iterdir())


def test_legacy_upload_key_requires_matching_child_grant(bridge, headers):
    key = "EXE-002:upload:cleaned_table"
    files = {"file": ("clean.csv", CSV)}
    response = bridge.post(API + "/files", files=files, headers=headers(key=key))
    assert response.status_code == 422 and response.json()["code"] == 9002

    form = dict(task_id="TSK-1", execution_id="EXE-002", version="1", kind="cleaned_table")
    for scope, resource, fields, supplied in (
        ("plan", "EXE-002", form, key),
        ("child", "EXE-003", form, key),
        ("child", "EXE-002", dict(form, execution_id="EXE-003"), key),
        ("child", "EXE-002", form, "EXE-002:upload:analysis"),
        ("child", "EXE-002", dict(form, kind="chart"), "EXE-002:upload:chart"),
        ("child", "EXE-002", form, "order:1"),
    ):
        token = access.issue(scope, resource)
        auth = {"Authorization": "Bearer " + token, "Idempotency-Key": supplied}
        response = bridge.post(API + "/files", files=files, data=fields, headers=auth)
        assert response.status_code == 422 and response.json()["code"] == 9002


def test_upload_and_binding(bridge, headers, engine, tmp_path):
    c = bridge
    key = headers()
    def send(raw):
        return c.post(API + "/files", files={"file": ("sales.csv", raw)}, headers=key)
    upload = data(send(CSV), 201)
    assert upload["precheck"]["duplicates"] == 1
    assert data(send(CSV), 201) == upload
    assert send(CSV + b"\n").status_code == 409
    assert len(list(tmp_path.iterdir())) == 1
    path = API + "/files/" + upload["file_id"]
    assert c.get(path, headers=headers("buyer2")).status_code == 403
    task_body = json.loads(Path("docs/examples/create_task_request.json").read_text(encoding="utf8"))
    task_body["input_files"] = [{"file_id": upload["file_id"]}]
    assert c.post(API + "/tasks", headers=headers("buyer2"), json=task_body).status_code == 403
    assert data(c.get(path, headers=headers()))["task_id"] is None
    assert c.get(path + "/download", headers=headers()).content == CSV
    assert "storage_key" not in data(c.get(path, headers=headers()))
    info, task = publish(c, headers)
    assert task["order_id"] is None
    with Session(engine) as db:
        assert db.get(File, info["file_id"]).task_id == task["task_id"]
    (tmp_path / list_key(engine, upload["file_id"])).write_bytes(b"changed")
    assert c.get(path + "/download", headers=headers()).status_code == 409


def list_key(engine, fid):
    with Session(engine) as db:
        return db.get(File, fid).storage_key


def test_transaction_query_rejects_business_ids_before_gateway(bridge, headers, monkeypatch):
    queried=[]
    def lookup(tx_id):
        queried.append(tx_id)
        return dict(tx_id=tx_id, validation_status='VALID', block_number=1)
    monkeypatch.setattr(remote, 'transaction_status', lookup)
    for invalid in ['ORD-example', 'bad-id', 'a'*63]:
        response=bridge.get(API+'/blockchain/transactions/'+invalid, headers=headers())
        assert response.status_code == 422
        assert '64' in response.json()['message']
    assert queried == []
    result=data(bridge.get(API+'/blockchain/transactions/'+'a'*64, headers=headers()))
    assert result['validation_status'] == 'VALID' and queried == ['a'*64]


def test_optional_inputs_and_supplement_before_escrow(bridge, headers, monkeypatch, engine):
    c = bridge
    body = dict(title='先保存需求', description='清洗并统计销售数据', requirements=['提供统计结果'])
    task = data(c.post(API + '/tasks', json=body, headers=headers()), 201)
    assert task['task_type'] == 'GENERAL' and task['input_files'] == []
    path = API + '/tasks/' + task['task_id']
    pid = data(c.post(path + '/plan', json={'revision': 1}, headers=headers()), 202)['plan_id']
    reason = '请补充 CSV 或 XLSX 数据表，再重新规划'
    monkeypatch.setattr(remote, 'call', lambda *a, **kw: dict(
        task_id=task['task_id'], plan_id=pid, task_revision=1,
        status='DRAFT', subtasks=[], reason=reason))
    ai.sync_plan(pid)
    draft = data(c.get(path, headers=headers()))
    assert draft['status'] == 'DRAFT' and draft['planning_reason'] == reason
    assert draft['order_id'] is None
    info = data(c.post(API + '/files', files={'file': ('sales.csv', CSV)}, headers=headers()), 201)
    edit = dict(revision=1, description=body['description'], requirements=body['requirements'],
                input_files=[{'file_id': info['file_id']}])
    assert c.patch(path, json=edit, headers=headers('buyer2')).status_code == 403
    revised = data(c.patch(path, json=edit, headers=headers()))
    assert revised['revision'] == 2 and revised['planning_reason'] is None
    assert revised['input_files'][0]['file_id'] == info['file_id']
    # 原附件可保留；更换输入会使旧报价失效。移除不删除历史文件记录。
    revised = data(c.patch(path, json={**edit, 'revision': 2}, headers=headers()))
    revised = data(c.patch(path, json={**edit, 'revision': 3, 'input_files': []}, headers=headers()))
    assert revised['revision'] == 4 and revised['input_files'] == []
    with Session(engine) as db:
        assert db.get(File, info['file_id']).task_id == task['task_id']


@pytest.mark.parametrize('filename,raw', [('notes.txt', b'input notes'),
    ('other.csv', b'name,value\na,10\n')])
def test_generic_attachments_cannot_quote_sales_services(bridge, headers, monkeypatch, filename, raw):
    info = data(bridge.post(API + '/files', files={'file': (filename, raw)}, headers=headers()), 201)
    task = data(bridge.post(API + '/tasks', json=dict(title='材料检查', description='统计销售额',
        requirements=['提供统计结果'], input_files=[{'file_id': info['file_id']}]), headers=headers()), 201)
    path = API + '/tasks/' + task['task_id']
    pid = data(bridge.post(path + '/plan', json={'revision': 1}, headers=headers()), 202)['plan_id']
    sample = json.loads(Path('docs/examples/plan.json').read_text(encoding='utf8'))
    monkeypatch.setattr(remote, 'call', lambda *a, **kw: dict(task_id=task['task_id'],
        plan_id=pid, task_revision=1, subtasks=sample['subtasks'][:1], total_amount=100))
    ai.sync_plan(pid)
    draft = data(bridge.get(path, headers=headers()))
    assert draft['status'] == 'DRAFT' and draft['planning_reason']
    assert draft['order_id'] is None


@pytest.mark.parametrize("failure", [
    {"status": "FAILED"},
    {"status": "DRAFT", "subtasks": [], "reason": "规划服务异常"},
])
def test_plan_failed_or_unknown(bridge, headers, monkeypatch, failure):
    _, task = publish(bridge, headers)
    path = API + "/tasks/" + task["task_id"]
    plan_id = data(bridge.post(path + "/plan", json={"revision": 1}, headers=headers()), 202)["plan_id"]
    def timeout(*args, **kwargs):
        raise Error(503, "测试超时")
    monkeypatch.setattr(remote, "call", timeout)
    with pytest.raises(Error):
        ai.sync_plan(plan_id)
    assert data(bridge.get(path, headers=headers()))["status"] == "PLANNING"
    result = dict(task_id=task["task_id"], plan_id=plan_id, task_revision=1,
                  status="PLANNING", subtasks=[])
    monkeypatch.setattr(remote, "call", lambda *args, **kwargs: result)
    ai.sync_plan(plan_id)
    assert data(bridge.get(path, headers=headers()))["status"] == "PLANNING"
    result.update(failure)
    ai.sync_plan(plan_id)
    assert data(bridge.get(path, headers=headers()))["status"] == "DRAFT"
    assert data(bridge.post(path + "/plan", json={"revision": 1}, headers=headers()), 202)["plan_id"] != plan_id


@pytest.mark.parametrize("recover", [True, False])
@pytest.mark.parametrize("automated", [False, True])
def test_file_to_escrow_and_delivery(bridge, headers, monkeypatch, engine, recover, automated):
    from backend.app import workflow
    c = bridge
    info, task = publish(c, headers)
    other, _ = publish(c, headers)
    task_id = task["task_id"]
    path = API + "/tasks/" + task_id
    plan_id = data(c.post(path + "/plan", json={"revision": 1}, headers=headers()), 202)["plan_id"]
    submitted, ledger, proofs = [], {}, {}
    review, roots = {}, []
    root_outputs = []
    review_submissions = []
    rid = None
    ai_report = {"total_score": 95, "decision": "APPROVE"}
    def service(target, url, *, body=None, **kwargs):
        if url == "/plans":
            assert body["input_files"][0]["sha256"] == info["sha256"]
            sample = json.loads(Path("docs/examples/plan.json").read_text(encoding="utf8"))
            return dict(task_id=task_id, task_revision=1, plan_id=plan_id,
                        subtasks=sample["subtasks"][:1], total_amount=100)
        if url == "/agents/AGT-001":
            return dict(agent_id="AGT-001", org_id="ORG-002", price=100,
                        status="AVAILABLE", capabilities=["data_cleaning"])
        if url == "/orders":
            submitted.append(body)
            ledger.update(body, status="ESCROWED", escrow_amount=100, escrow_tx_id="TX-1", user_id="USR-001")
            raise Error(503, "测试网关响应丢失")
        if url == f"/tasks/{task_id}/order" or url == "/orders/" + ledger["order_id"]:
            return ledger
        if url.startswith("/transactions/"):
            return dict(tx_id=url.split("/")[-1], validation_status="VALID", block_number=12)
        if url == "/executions":
            roots.append(body["execution_id"])
            if recover:
                raise Error(503, "模拟执行回执丢失")
            return dict(execution_id=body["execution_id"], status="PENDING")
        if roots and url == "/executions/" + roots[0]:
            return dict(execution_id=roots[0], order_id=order_id, task_id=task_id, plan_id=plan_id, round=1,
                        status="COMPLETED" if root_outputs else "RUNNING", outputs=root_outputs)
        if url == "/executions/EXE-002":
            return dict(execution_id="EXE-002", status="COMPLETED", metrics={"duration_ms": 123})
        if url == "/orders/" + ledger["order_id"] + "/reviews":
            review.update(body, order_id=ledger["order_id"], votes=[], status="OPEN", start_tx_id="TX-OPEN")
            review_submissions.append(body["review_id"])
            if automated and recover:
                raise Error(503, "验收已上链但响应丢失")
            return {"tx_id": "TX-OPEN"}
        if url == "/reviews/" + str(rid):
            return review if target == remote.GATEWAY else ai_report
        if url == "/reviews":
            assert body["file_ids"] and body["file_token"]
            review["votes"] = [dict(role="AI_REVIEWER", voter_id="AI-001", round=1, decision="APPROVE",
                                    report_hash=digest(ai_report), tx_id="TX-AI")]
            return {"review_id": rid}
        if url == "/reviews/" + str(rid) + "/votes":
            assert kwargs["user"] == "USR-001" and body["comment"] == "成果符合要求"
            review["votes"].append(dict(body, voter_id="USR-001", role="CLIENT", tx_id="TX-END"))
            review["status"] = "APPROVED"
            ledger.update(status="SETTLED", settlement_tx_id="TX-END", escrow_amount=0)
            return dict(business_id=rid, tx_id="TX-END", validation_status="VALID")
        if url == "/orders/" + ledger["order_id"] + "/settlement":
            return dict(order_id=ledger["order_id"], total_amount=100, status="SETTLED",
                        settlement_tx_id="TX-END", distributions=[dict(org_id="ORG-002", amount=100)])
        if url in proofs:
            return proofs[url]
        raise AssertionError(url)
    monkeypatch.setattr(remote, "call", service)
    plan = ai.sync_plan(plan_id)
    assert plan["subtasks"][0]["description"] == "清洗数据"
    confirm = {k: plan[k] for k in ("plan_id", "plan_hash", "total_amount")}
    key = headers()
    order_id = data(c.post(path + "/confirm", json=confirm, headers=key), 202)["order_id"]
    rid = workflow.review_id_for(order_id) if automated else "REV-1"
    assert data(c.post(path + "/confirm", json=confirm, headers=key), 202)["order_id"] == order_id
    assert data(c.get(path, headers=headers()))["order_id"] == order_id
    assert chain.escrow(order_id) == "UNKNOWN"
    if automated:
        workflow.advance_order(order_id)
        assert not roots
    with pytest.raises(Error):
        ai.start_execution(order_id)
    assert chain.escrow(order_id) == "VALID" and len(submitted) == 1
    assert chain.escrow(order_id) is None
    if recover:
        with pytest.raises(Error):
            ai.start_execution(order_id)
        assert data(c.get(path, headers=headers()))["status"] == "ESCROWED"
        assert worker.run_once()[1] == 0
    if automated:
        workflow.advance_order(order_id)
    root = ai.start_execution(order_id)["execution_id"]
    assert len(roots) == 1
    assert ai.start_execution(order_id)["execution_id"] == root
    def send(event, key=None):
        return c.post(API + "/internal/execution-events", json=event,
                      headers={"Authorization": "Bearer " + "test"*10, "Idempotency-Key": key or uuid4().hex})
    event = json.loads(Path("docs/examples/execution_event.json").read_text(encoding="utf8"))
    event["task_id"] = task_id
    event["payload"]["parent_execution_id"] = root
    assert c.post(API + "/internal/execution-events", json=event, headers=headers()).status_code == 403
    start_key = uuid4().hex
    with monkeypatch.context() as missing_grant:
        missing_grant.delenv("FILE_GRANT_SECRET")
        assert send(event, start_key).status_code == 503
    with Session(engine) as db:
        assert db.get(Execution, event["execution_id"]) is None
        assert db.get(ExecutionLog, event["event_id"]) is None
        assert db.scalar(select(IdempotencyRequest.id).filter_by(idempotency_key=start_key)) is None
    started = data(send(event, start_key))
    assert data(send(event))["seq"] == started["seq"]
    assert send(dict(event, payload={})).status_code == 409
    assert send(dict(event, event_type="ORDER_SETTLED")).status_code == 422
    grant = {"Authorization": "Bearer " + started["file_token"]}
    assert c.get(API + "/files/" + info["file_id"] + "/download", headers=grant).content == CSV
    assert c.get(API + "/files/" + other["file_id"], headers=grant).status_code == 403
    progress = dict(event, event_type="AGENT_PROGRESS", event_id="EVT-2",
                    payload={"progress": 45, "token": "do-not-publish",
                             "settlement_tx_id": "unverified", "status": "SETTLED"})
    assert data(send(progress))["seq"] == started["seq"] + 1
    after = started["seq"]
    with c.websocket_connect(f"{API}/ws/tasks/{task_id}?after_seq={after}") as ws:
        ws.send_text(headers()["Authorization"])
        assert ws.receive_json()["payload"] == {"progress": 45}
    for kind, name, raw in [("cleaned_table", "clean.csv", CSV), ("change_log", "log.json", b"{}")]:
        form = dict(task_id=task_id, execution_id=event["execution_id"], version="1", kind=kind)
        eid = event["execution_id"]
        upload_key = f"{eid}:upload:{kind}" if kind == "cleaned_table" else uuid4().hex
        auth = {**grant, "Idempotency-Key": upload_key}
        request = dict(files={"file": (name, raw)}, data=form, headers=auth)
        result = data(c.post(API + "/files", **request), 201)
        assert data(c.post(API + "/files", **request), 201) == result
        with Session(engine) as db:
            assert db.scalar(select(IdempotencyRequest.id).filter_by(
                actor_id=eid, operation="artifact.upload", idempotency_key=upload_key
            )) is not None
        aid = result["artifact_id"]
        proofs[f"/orders/{order_id}/evidence/{aid}/1"] = dict(
            order_id=order_id, artifact_id=aid, version=1, sha256=result["sha256"], round=1,
            subtask_id="SUB-001", agent_id="AGT-001", kind=kind, tx_id="TX-" + aid)
        items = data(c.get(path + "/artifacts", headers=headers()))["items"]
        assert next(x for x in items if x["artifact_id"] == aid)["evidence_status"] == "UNKNOWN"
        chain.verify_delivery(aid, 1)
    if recover:
        assert worker.run_once()[1] == 0
        recovery.recover_execution("EXE-002")
        late = dict(event, event_id="EVT-late-completion", event_type="AGENT_COMPLETED", payload={})
        receipt = data(send(late))
        assert data(send(late)) == receipt
        assert send(dict(late, payload={"subtask_id": "SUB-wrong"})).status_code == 409
        assert send(dict(late, event_id="EVT-wrong-completion", payload={"subtask_id": "SUB-wrong"})).status_code == 409
        with Session(engine) as db:
            assert len(db.scalars(select(ExecutionLog).filter_by(
                execution_id="EXE-002", event_type="AGENT_COMPLETED")).all()) == 1
    else:
        data(send(dict(event, event_id="EVT-3", event_type="AGENT_COMPLETED", payload={})))
    assert c.get(API + "/files/" + info["file_id"], headers=grant).status_code == 403
    # 已结束的子执行重放启动事件时只返回原回执，不重新签发文件权限。
    assert data(send(event)) == {"event_id": started["event_id"], "seq": started["seq"]}
    items = data(c.get(path + "/artifacts", headers=headers()))["items"]
    assert [x["evidence_status"] for x in items] == ["VALID", "VALID"]
    for sample, expected in [(raw, True), (raw+b"!", False)]:
        verified = data(c.post(API + "/evidence/verify", data={"artifact_id": aid, "version": "1"},
                               files={"file": (name, sample)}, headers=headers()))
        assert verified["matched"] is expected
    log = data(c.get(path + f"/logs?after_seq={after}", headers=headers()))["items"]
    assert log[0]["event_id"] == "EVT-2" and "do-not-publish" not in str(log)
    assert c.get(path + "/logs", headers=headers("buyer2")).status_code == 403
    assert len(data(c.get(path + "/trace?cursor=", headers=headers()))["items"]) == 3
    first = data(c.get(path + f"/logs?after_seq={after}&cursor=&limit=1", headers=headers()))
    second = data(c.get(path + f"/logs?after_seq={after}&cursor={first['next_cursor']}&limit=1",
                        headers=headers()))
    assert first["items"] + second["items"] == log[:2]
    for invalid in ("-1", "abc", str(2**63)):
        assert c.get(path + "/logs?cursor=" + invalid, headers=headers()).status_code == 422
    with Session(engine) as db:
        assert db.get(Order, order_id).escrow_amount == 100
        assert db.get(Task, task_id).status == "RUNNING"
        assert len(db.scalars(select(ExecutionLog).filter_by(event_type="AGENT_STARTED")).all()) == 1
    # 本地子执行已结束，编排端仍在收尾时不得先发起验收。
    with pytest.raises(Error, match="等待编排端"):
        chain.start_review(order_id, rid, 1)
    assert not review_submissions
    root_outputs.extend(proofs.values())
    if automated:
        # 成果未齐时不允许开启验收。
        with monkeypatch.context() as incomplete:
            incomplete.setattr(chain, "review_manifest", lambda *args: (_ for _ in ()).throw(Error(409, "存证未齐")))
            with pytest.raises(Error):
                workflow.advance_order(order_id)
        assert not review
        if recover:
            with pytest.raises(Error):
                workflow.advance_order(order_id)
        workflow.advance_order(order_id)
        assert review_submissions == [rid]
        assert data(c.get(path, headers=headers()))["current_review_id"] == rid
        assert data(c.get(API + "/reviews/" + rid, headers=headers()))["status"] == "OPEN"
        assert c.get(API + "/reviews/" + rid, headers=headers("buyer2")).status_code == 403
        workflow.advance_order(order_id)
    else:
        assert chain.start_review(order_id, rid, 1) == rid
    with pytest.raises(Error) as denied:
        chain.submit_vote(Actor("USR-005", "ORG-004", "SUPERVISOR"), rid, "vote",
                          number=1, manifest_hash=review["artifact_manifest_hash"], decision="APPROVE")
    assert denied.value.status == 403
    if not automated:
        ai.request_review(rid)
    report_path = API + "/reviews/" + rid + "/ai-report"
    assert c.get(report_path, headers=headers("buyer2")).status_code == 403
    review["votes"][0]["report_hash"] = "a"*64
    assert c.get(report_path, headers=headers()).status_code == 409
    review["votes"][0]["report_hash"] = digest(ai_report)
    assert data(c.get(report_path, headers=headers()))["vote_tx_id"] == "TX-AI"
    assert data(c.get(report_path, headers=headers()))["total_score"] == 95
    if automated:
        with monkeypatch.context() as pending_vote:
            verify = remote.verify_tx
            def pending(tx_id):
                if tx_id == "TX-AI":
                    raise Error(409, "AI 票待确认")
                return verify(tx_id)
            pending_vote.setattr(remote, "verify_tx", pending)
            with pytest.raises(Error):
                workflow.sync_review(rid)
        assert data(c.get(API + "/reviews/" + rid, headers=headers()))["votes"] == []
        vote_path = API + "/reviews/" + rid + "/votes"
        body = dict(round=1, artifact_manifest_hash=review["artifact_manifest_hash"],
                    decision="APPROVE", comment="成果符合要求")
        assert c.post(vote_path, json=body, headers=headers("buyer2")).status_code == 403
        vote_headers = headers()
        receipt = data(c.post(vote_path, json=body, headers=vote_headers), 202)
        assert workflow.run_once()[1] == 0
        assert data(c.post(vote_path, json=body, headers=vote_headers), 202) == receipt
        assert c.post(vote_path, json=dict(body, decision="REJECT"), headers=vote_headers).status_code == 409
        assert data(c.get(API + "/reviews/" + rid, headers=headers()))["status"] == "APPROVED"
        assert len(data(c.get(vote_path, headers=headers()))["items"]) == 2
        assert len(data(c.get(API + "/reviews", headers=headers()))["items"]) == 1
        assert workflow.run_once()[1] == 0
    elif recover:
        # 验证终态回查的映射，不在后端模拟合约判断退款条件。
        ledger.update(status="REFUNDED", refund_reason="REVIEW_REJECTED", refund_tx_id="TX-REFUND",
                      escrow_amount=0)
    else:
        ledger.update(status="SETTLED", settlement_tx_id="TX-END", escrow_amount=0)
    if not automated:
        assert chain.reconcile_terminal(order_id)
    assert not chain.reconcile_terminal(order_id)
    settled = data(c.get(API + "/orders/" + order_id + "/settlement", headers=headers()))
    assert settled["status"] == ledger["status"]
    with Session(engine) as db:
        assert db.get(Order, order_id).escrow_amount == 0


@pytest.mark.parametrize("tx_id", ["abc", "a"*63, "a"*65, "A"*64, "z"*64])
def test_invalid_transaction_id(bridge, headers, tx_id, monkeypatch):
    monkeypatch.setattr(remote, "transaction_status", lambda _: pytest.fail("非法编号不应转发"))
    assert bridge.get(API + "/blockchain/transactions/" + tx_id, headers=headers()).status_code == 422
