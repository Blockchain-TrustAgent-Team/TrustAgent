"""所有外部服务均为测试替身；这些结果不代表真实 Fabric 或模型实验。"""
import asyncio
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai.orchestrator.engine import Engine
from ai.orchestrator.main import create_app
from ai.orchestrator.models import ExecuteRequest, Intent, PlanRequest, ReviseRequest
from ai.orchestrator.planner import Planner, build_parts
from ai.orchestrator.protocol import CAPS, KINDS, Error, check_graph, snapshot
from ai.orchestrator.store import Store
from shared.llm import JsonModel, ModelError


def run(awaitable):
    return asyncio.run(awaitable)


def plan_request(description="原表去重、统计、绘图、经营建议和中文 PDF 报告", **changes):
    return {"task_id": "TSK-test", "plan_id": "PLN-test", "task_revision": 1,
            "description": description, "requirements": [],
            "input_files": [{"file_id": "FIL-input", "filename": "sales.csv", "sha256": "a" * 64}], **changes}


class FakeServices:
    """只存在于测试中；不提供生产环境的伪造通过开关。"""
    def __init__(self):
        self.catalog = [dict(agent_id=f"AGT-{i}", org_id="ORG-002" if i < 2 else "ORG-003",
                             capabilities=[cap], status="AVAILABLE", supported_inputs=["csv", "xlsx", "json"],
                             price=[100, 200, 150, 200, 250][i]) for i, cap in enumerate(CAPS)]
        self.calls, self.events, self.jobs, self.failures = [], [], {}, {}
        self.valid, self.refuse, self.unknown, self.event_down = True, False, False, False
        self.fail_cap = None
        self.fail_attempts = set()
        self.active, self.max_active = set(), 0
        self.finished = set()
        self.previous = {}
        self.order_body, self.review = {}, {}

    async def agents(self, service):
        org = "ORG-002" if service == "org2" else "ORG-003"
        return [copy.deepcopy(a) for a in self.catalog if a["org_id"] == org]

    async def valid_tx(self, tx):
        return self.valid

    async def order(self, order_id):
        return copy.deepcopy(self.order_body)

    def bind(self, plan):
        locked = {k: plan[k] for k in ("task_id", "plan_id", "task_revision", "description", "requirements", "input_files", "subtasks", "plan_hash", "total_amount")}
        body = dict(execution_id="EXE-root", task_id=plan["task_id"], plan_id=plan["plan_id"], order_id="ORD-test",
                    round=1, escrow_tx_id="TX-escrow", plan=locked, input_files=plan["input_files"])
        self.order_body = {**snapshot(plan), "order_id": "ORD-test", "status": "ESCROWED", "escrow_tx_id": "TX-escrow", "escrow_amount": plan["total_amount"]}
        return ExecuteRequest.model_validate(body)

    async def call(self, service, method, path, body=None, key=None):
        self.calls.append((service, method, path, copy.deepcopy(body), key))
        if path.endswith("/evaluate"):
            agent = next(a for a in self.catalog if a["agent_id"] == path.split("/")[2])
            return dict(agent_id=agent["agent_id"], subtask_id=body["subtask_id"], accepted=not self.refuse,
                        quoted_price=agent["price"] if not self.refuse else None, reason="测试拒单" if self.refuse else "")
        if service == "backend":
            if self.event_down:
                raise Error(503, "测试后端不可用")
            self.events.append(body)
            return body
        if "/failures/" in path:
            return self.failures.get(path, {})
        if path.startswith("/reviews/"):
            return self.review
        if path.endswith("/execute"):
            self.jobs[body["execution_id"]] = copy.deepcopy(body)
            if self.unknown:
                raise Error(503, "测试派发超时")
            return dict(execution_id=body["execution_id"], status="PENDING")
        if path.startswith("/executions/"):
            identity = path.rsplit("/", 1)[1]
            job = self.jobs[identity]
            if self.unknown:
                raise Error(503, "测试查询超时")
            agent = next(a for a in self.catalog if a["agent_id"] == next(c[2].split("/")[2] for c in self.calls if c[2].endswith("/execute") and c[3]["execution_id"] == identity))
            cap = agent["capabilities"][0]
            if cap == self.fail_cap and job["attempt"] in self.fail_attempts:
                tx = "TX-fail-" + identity
                failure = {k: job[k] for k in ("order_id", "round", "subtask_id", "attempt", "execution_id")}
                failure["tx_id"] = tx
                self.failures[f"/orders/ORD-test/failures/{job['round']}/{job['subtask_id']}/{job['attempt']}"] = failure
                return dict(execution_id=identity, status="FAILED", failure_tx_id=tx)
            if cap in ("visualization", "insight"):
                self.active.add(cap)
                self.max_active = max(self.max_active, len(self.active))
                await asyncio.sleep(0.01)
                self.active.remove(cap)
            if cap == "report":
                assert {"visualization", "insight"} <= self.finished
            previous = {o["kind"]: o for o in self.previous.get(job["subtask_id"], [])} if job["round"] == 2 else {}
            outputs = [dict(artifact_id=previous[k]["artifact_id"] if k in previous else "ART-" + identity + "-" + k,
                            file_id="FIL-" + identity + "-" + k, sha256="b" * 64, kind=k,
                            version=previous[k]["version"] + 1 if k in previous else 1) for k in sorted(KINDS[cap])]
            self.finished.add(cap)
            self.previous[job["subtask_id"]] = outputs
            return dict(execution_id=identity, status="COMPLETED", outputs=outputs, metrics={"duration_ms": 1})
        raise AssertionError((service, method, path))


@pytest.fixture
def state(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    yield store
    store.close()


@pytest.mark.parametrize("description,amount,capabilities", [
    ("只去重，保留清洗表和变更记录", 100, {"data_cleaning"}),
    ("使用已去重的表，统计并绘图", 350, {"data_analysis", "visualization"}),
    ("原表去重、统计、绘图、经营建议和中文 PDF 报告", 900, set(CAPS)),
    ("原表去重、统计、绘图和报告，不需要经营建议", 700, set(CAPS) - {"insight"}),
])
def test_different_demands(description, amount, capabilities):
    plan = run(Planner(FakeServices()).generate(plan_request(description)))
    assert plan["status"] == "QUOTED"
    assert plan["total_amount"] == amount
    assert {p["capability"] for p in plan["subtasks"]} == capabilities


def test_hash_interoperates_with_backend_and_examples():
    from backend.app.domain.plans import snapshot as backend_snapshot
    from backend.app.services.quotes import proposals
    services = FakeServices()
    plan = run(Planner(services).generate(plan_request()))
    task = {**plan, "revision": plan["task_revision"]}
    assert snapshot(plan) == backend_snapshot(task, plan["plan_id"], proposals(plan["subtasks"]))
    example = lambda name: json.loads(Path(f"docs/examples/{name}.json").read_text(encoding="utf8"))
    data = {**example("task"), **example("plan")}
    assert snapshot(data)["plan_hash"] == example("order")["plan_hash"]


def test_refusal_and_busy_are_free():
    services = FakeServices()
    services.refuse = True
    result = run(Planner(services).generate(plan_request("只清洗")))
    assert result["status"] == "DRAFT" and result["total_amount"] == 0 and not result["plan_hash"]
    assert result["subtasks"][0]["reason"] == "测试拒单"
    services.catalog[0]["status"] = "BUSY"
    result = run(Planner(services).generate(plan_request("只清洗")))
    assert not result["subtasks"][0]["accepted"]


def test_no_unknown_or_cyclic_tools():
    with pytest.raises(Error):
        build_parts({"shell"}, "执行")
    parts = build_parts({"data_cleaning", "data_analysis"}, "执行")
    parts[0]["dependencies"] = [parts[1]["subtask_id"]]
    with pytest.raises(Error):
        check_graph(parts)


def test_parallel_execution_and_registration_before_dispatch(state):
    services = FakeServices()
    plan = run(Planner(services).generate(plan_request()))
    body = services.bind(plan)
    engine = Engine(state, services)
    run(engine.verify_order(body.model_dump()))
    engine.create(body, "start")
    result = run(engine.run(body.execution_id))
    assert result["status"] == "COMPLETED" and len(result["outputs"]) == 6
    assert services.max_active == 2
    for child in result["children"]:
        start = next(i for i, c in enumerate(services.calls) if c[2].endswith("execution-events") and c[3]["event_type"] == "AGENT_STARTED" and c[3]["execution_id"] == child["execution_id"])
        dispatch = next(i for i, c in enumerate(services.calls) if c[2].endswith("/execute") and c[3]["execution_id"] == child["execution_id"])
        assert start < dispatch


def test_no_execution_before_valid_escrow(state):
    services = FakeServices()
    body = services.bind(run(Planner(services).generate(plan_request("只清洗"))))
    services.valid = False
    with pytest.raises(Error, match="VALID"):
        run(Engine(state, services).verify_order(body.model_dump()))
    assert not services.jobs


@pytest.mark.parametrize("failed_attempts,expected,attempts", [({1}, "COMPLETED", [1, 2]), ({1, 2}, "FAILED", [1, 2])])
def test_one_confirmed_retry_only(state, failed_attempts, expected, attempts):
    services = FakeServices()
    body = services.bind(run(Planner(services).generate(plan_request("只清洗"))))
    services.fail_cap, services.fail_attempts = "data_cleaning", failed_attempts
    engine = Engine(state, services)
    engine.create(body, "start")
    result = run(engine.run(body.execution_id))
    assert result["status"] == expected
    assert [c["attempt"] for c in result["children"]] == attempts
    assert len({c["execution_id"] for c in result["children"]}) == 2


def test_unknown_dispatch_recovers_without_resubmit(tmp_path):
    path = tmp_path / "restart.sqlite3"
    services, state = FakeServices(), Store(path)
    body = services.bind(run(Planner(services).generate(plan_request("只清洗"))))
    services.unknown = True
    engine = Engine(state, services)
    engine.create(body, "start")
    result = run(engine.run(body.execution_id))
    assert result["status"] == "RUNNING" and len(result["children"]) == 1
    state.close()
    services.unknown = False
    state = Store(path)
    result = run(Engine(state, services).run(body.execution_id))
    assert result["status"] == "COMPLETED"
    assert len([c for c in services.calls if c[2].endswith("/execute")]) == 1
    state.close()


def test_event_failure_does_not_dispatch(state):
    services = FakeServices()
    body = services.bind(run(Planner(services).generate(plan_request("只清洗"))))
    services.event_down = True
    engine = Engine(state, services)
    engine.create(body, "start")
    result = run(engine.run(body.execution_id))
    assert not services.jobs and result["status"] == "PENDING"


def test_revision_closure_reuses_unchanged_outputs_and_versions(state):
    services = FakeServices()
    body = services.bind(run(Planner(services).generate(plan_request())))
    engine = Engine(state, services)
    engine.create(body, "start")
    first = run(engine.run(body.execution_id))
    chart = next(p for p in first["plan"]["subtasks"] if p["capability"] == "visualization")
    child = next(c for c in first["children"] if c["subtask_id"] == chart["subtask_id"])
    services.order_body["status"] = "REVISING"
    services.review = dict(review_id="REV-test", order_id="ORD-test", round=1, status="REJECTED",
                           votes=[{"rejected_artifact_ids": [child["outputs"][0]["artifact_id"]]}])
    req = ReviseRequest(round=2, subtask_id=chart["subtask_id"], reason="图表修正", review_id="REV-test")
    second = run(engine.revise(body.execution_id, req, "revise"))
    result = run(engine.run(second["execution_id"]))
    assert result["status"] == "COMPLETED"
    assert len([c for c in result["children"] if c.get("reused_from_execution_id")]) == 3
    assert sorted(o["version"] for o in result["outputs"]) == [1, 1, 1, 1, 2, 2]
    services.order_body["status"] = "SETTLED"
    assert run(engine.revise(body.execution_id, req, "revise"))["execution_id"] == second["execution_id"]


def test_dispatch_not_received_is_resubmitted_with_original_identity(state):
    services = FakeServices()
    body = services.bind(run(Planner(services).generate(plan_request("只清洗"))))
    engine = Engine(state, services)
    engine.create(body, "start")
    original = services.call
    posts = []

    async def interrupted(service, method, path, payload=None, key=None):
        if method == "POST" and path.endswith("/execute"):
            posts.append((path, copy.deepcopy(payload), key))
            if len(posts) == 1:
                raise Error(503, "请求未到达执行服务")
        if method == "GET" and path.startswith("/executions/") and path.rsplit("/", 1)[1] not in services.jobs:
            raise Error(404, "执行不存在")
        return await original(service, method, path, payload, key)

    services.call = interrupted
    assert run(engine.run(body.execution_id))["status"] == "RUNNING"
    # 重建调度器模拟进程重启，仍使用持久化的子执行编号。
    result = run(Engine(state, services).run(body.execution_id))
    assert result["status"] == "COMPLETED"
    assert len(posts) == 2 and posts[0] == posts[1]
    assert len(result["children"]) == 1 and result["children"][0]["attempt"] == 1


def test_known_running_child_resumes_with_fresh_grant_and_same_execution(state):
    services=FakeServices()
    body=services.bind(run(Planner(services).generate(plan_request("只清洗"))))
    engine=Engine(state,services)
    engine.create(body,"start")
    original=services.call
    posts=[]
    grants=[]
    async def call(service,method,path,payload=None,key=None):
        if service=='backend' and payload.get('event_type')=='AGENT_STARTED':
            result=await original(service,method,path,payload,key)
            grants.append('test-grant-'+str(len(grants)))
            return {**result,'file_token':grants[-1]}
        if method=='POST' and path.endswith('/execute'):
            posts.append(copy.deepcopy(payload))
            assert key==payload['execution_id']
        if method=='GET' and path.startswith('/executions/') and len(posts)<2:
            return dict(execution_id=path.rsplit('/',1)[1],status='RUNNING')
        return await original(service,method,path,payload,key)
    services.call=call
    assert run(engine.run(body.execution_id))['status']=='RUNNING'
    result=run(Engine(state,services).run(body.execution_id))
    assert result['status']=='COMPLETED'
    assert len(posts)==2 and posts[0]['file_token']!=posts[1]['file_token']
    assert {k:v for k,v in posts[0].items() if k!='file_token'}=={k:v for k,v in posts[1].items() if k!='file_token'}
    assert len(result['children'])==1 and result['children'][0]['attempt']==1
    assert 'file_token' not in json.dumps(state.get('execution',body.execution_id))


def test_unsupported_model_intent_does_not_request_offers():
    class Model:
        async def generate(self, system, request, schema):
            return Intent(capabilities=[]), {}
    services = FakeServices()
    with pytest.raises(Error, match='没有支持'):
        run(Planner(services, mode='llm', model=Model()).generate(
            plan_request('将这段文字翻译成英文', input_files=[])))
    assert services.calls == []


@pytest.mark.parametrize('files', [[], [{'file_id': 'FIL-notes', 'filename': 'notes.txt', 'sha256': 'a'*64}]])
def test_sales_materials_checked_before_offers(files):
    services = FakeServices()
    with pytest.raises(Error, match='CSV'):
        run(Planner(services).generate(plan_request(input_files=files)))
    assert services.calls == []


def test_http_auth_idempotency_and_validation(state,monkeypatch):
    monkeypatch.setenv('ORCHESTRATOR_PLANNER','rules')
    services = FakeServices()
    app = create_app(store=state, services=services, token="test-token", background=False)
    h = {"Authorization": "Bearer test-token", "Idempotency-Key": "test-key"}
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/api/v1/plans", json=plan_request()).status_code == 401
        first = client.post("/api/v1/plans", json=plan_request(), headers=h)
        assert first.status_code == 202
        assert client.post("/api/v1/plans", json=plan_request(), headers=h).json()["data"] == first.json()["data"]
        assert client.post("/api/v1/plans", json=plan_request("不同需求"), headers=h).status_code == 409
        client.portal.call(app.state.tick)
        quoted = client.get("/api/v1/plans/PLN-test", headers=h).json()["data"]
        assert quoted["status"] == "QUOTED" and quoted["total_amount"] == 900
        assert client.post("/api/v1/plans", json=plan_request(signer="Org4"), headers=h).status_code == 422
        empty = plan_request(input_files=[], plan_id='PLN-empty')
        assert client.post('/api/v1/plans', json=empty,
                           headers={**h, 'Idempotency-Key': 'empty'}).status_code == 202
        client.portal.call(app.state.tick)
        missing = client.get('/api/v1/plans/PLN-empty', headers=h).json()['data']
        assert missing['status'] == 'DRAFT' and missing['subtasks'] == []
        assert '补充' in missing['reason'] and 'CSV' in missing['reason']


def test_model_configuration_and_structured_output(monkeypatch):
    import shared.llm as llm
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ModelError):
        run(JsonModel(base_url="", model="", api_key="").generate("s", {}, Intent))
    monkeypatch.setattr(llm, "json_request", lambda *a, **k: {"choices": [{"message": {"content": '{"capabilities":["shell"]}'}}]})
    with pytest.raises(ModelError, match="结构化"):
        run(JsonModel("https://example.test/v1", "model", "secret").generate("s", {}, Intent))
