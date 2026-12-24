"""08/09/10 真实 HTTP 入口和文件计算；仅后端存储、网关为测试边界。

禁止将这里的网关回执用于正式演示。所有测试凭证、编号、文件都在临时环境。
"""
import asyncio
import copy
import json
from contextlib import ExitStack
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from io import BytesIO

from ai.orchestrator.clients import Services
from ai.orchestrator.main import create_app as orchestrator_app
from ai.orchestrator.models import ExecuteRequest, PlanRequest
from ai.orchestrator.protocol import Error, new_id, snapshot
from ai.orchestrator.store import Store
from ai.org2_agents.main import create_app as org2_app
from ai.org2_agents.service import Service
from ai.org2_agents.service import BINDING_DEFINITIONS as ORG2_DEFINITIONS
from ai.org2_agents.store import Store as Org2Store
from ai.org2_agents.transport import Transport
from ai.org3_agents.jobs import Journal
from ai.org3_agents.main import create_app as org3_app
from ai.org3_agents.service import Generator
from ai.org3_agents.service import BINDING_DEFINITIONS as ORG3_DEFINITIONS
from ai.org3_agents.transport import Remote
from backend.app.integrations import access, storage


class Boundary:
    def __init__(self, source):
        self.task, self.plan, self.order_id = new_id("TSK"), new_id("PLN"), new_id("ORD")
        raw = Path("datasets/sales/sales." + source).read_bytes()
        self.original = {"file_id": new_id("FIL"), "filename": "sales." + source,
                         "sha256": storage.hashlib.sha256(raw).hexdigest()}
        self.files = {self.original["file_id"]: ({**self.original, "task_id": self.task}, raw)}
        self.order, self.registered, self.evidence, self.uploads = {}, {}, {}, {}

    def grant(self, token):
        result = access.parse(token)
        assert result.scope == "child" and result.resource in self.registered
        return result.resource

    def download(self, file_id, token):
        eid = self.grant(token)
        assert file_id in self.registered[eid]["input_files"]
        return self.files[file_id]

    def upload(self, fields, name, raw, key, token):
        eid = self.grant(token)
        assert eid == fields["execution_id"]
        if key in self.uploads:
            return self.uploads[key]
        checked = storage.inspect_bytes(name, raw, fields["kind"])
        meta = dict(file_id=new_id("FIL"), artifact_id=fields.get("artifact_id", new_id("ART")),
                    task_id=self.task, subtask_id=self.registered[eid]["subtask_id"], filename=name,
                    kind=fields["kind"], version=fields["version"], sha256=checked["sha256"])
        self.files[meta["file_id"]] = (meta, raw)
        self.uploads[key] = meta
        return meta

    def get(self, path):
        if path.startswith("/transactions/"):
            return {"tx_id": path.rsplit("/", 1)[1], "validation_status": "VALID"}
        if "/evidence/" in path:
            return self.evidence[path.split("/evidence/")[1]]
        if path == "/orders/" + self.order_id:
            return copy.deepcopy(self.order)
        raise AssertionError(path)

    def post(self, path, body, key):
        assert path.endswith("/evidence")
        result = dict(body, order_id=self.order_id, business_id=self.order_id,
                      tx_id=new_id("TX"), validation_status="VALID")
        self.evidence[body["artifact_id"] + "/" + str(body["version"])] = result
        return result


class Org2Boundary(Transport):
    def __init__(self, boundary):
        super().__init__()
        self.boundary = boundary

    def get(self, service, path):
        return self.boundary.get(path)

    def post(self, service, path, body, key):
        return self.boundary.post(path, body, key)

    def download(self, file_id):
        return self.boundary.download(file_id, self.grant.get())

    def upload(self, content, filename, fields, key):
        return self.boundary.upload(fields, filename, content, key, self.grant.get())


class Org3Boundary(Remote):
    def __init__(self, boundary):
        super().__init__("ORG3")
        self.boundary = boundary

    def get(self, path):
        return self.boundary.get(path)

    def post(self, path, body, key):
        return self.boundary.post(path, body, key)

    def download(self, task_id, file_id, token):
        return self.boundary.download(file_id, token)

    def upload(self, fields, filename, content, token):
        return self.boundary.upload(fields, filename, content, fields["execution_id"] + "-upload", token)


class InProcessServices(Services):
    def __init__(self, boundary, org2, org3):
        self.boundary, self.clients = boundary, {"org2": org2, "org3": org3}

    async def call(self, service, method, path, body=None, key=None):
        if service == "gateway":
            return self.boundary.get(path)
        if service == "backend":
            if body["event_type"] == "AGENT_STARTED":
                self.boundary.registered[body["execution_id"]] = body["payload"]
                return {"event_id": body["event_id"], "input_files": body["payload"]["input_files"],
                        "file_token": access.issue("child", body["execution_id"])}
            return {"event_id": body["event_id"]}
        headers = {"Authorization": "Bearer test-caller", "Idempotency-Key": key or "read"}
        response = await asyncio.to_thread(self.clients[service].request, method, "/api/v1" + path,
                                           headers=headers, **({"json": body} if body is not None else {}))
        if response.status_code not in (200, 201, 202):
            raise Error(response.status_code, response.text)
        return response.json()["data"]


@pytest.mark.parametrize("source", ["csv", "xlsx"])
@pytest.mark.parametrize("description,amount", [
    ("原表去重，保留变更记录", 100),
    ("原表去重、统计并绘图", 450),
    ("原表去重、统计、绘图和中文 PDF 报告，不需要经营建议", 700),
    ("原表去重、统计、绘图、经营建议和中文 PDF 报告", None),
])
def test_real_agents_and_artifacts(tmp_path, monkeypatch, source, description, amount):
    monkeypatch.setenv("ORCHESTRATOR_PLANNER", "rules")
    monkeypatch.setenv("FILE_GRANT_SECRET", "test-grant-secret-" * 3)
    monkeypatch.setenv("ORG3_SERVICE_TOKEN", "test-caller")
    for key in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("ORG2_CALLER_TOKEN", "test-caller")
    monkeypatch.setenv("ORG3_AGENTS_TOKEN", "test-reader")
    prices = {"data_cleaning": 100, "data_analysis": 200, "visualization": 150, "insight": 200, "report": 250}
    def directory(token):
        org, definitions = ("ORG-002", ORG2_DEFINITIONS) if token == "test-caller" else ("ORG-003", ORG3_DEFINITIONS)
        return dict(code=0, data=dict(items=[dict(agent_id=new_id("AGT"), org_id=org,
            service_key=key, name=key, capabilities=value["capabilities"],
            price=prices[value["capabilities"][0]], registration_tx_id="test-registration")
            for key, value in definitions.items()]))
    directories = {token: directory(token) for token in ("test-caller", "test-reader")}
    monkeypatch.setattr("shared.agent_bindings.json_request", lambda url, *, token, **kwargs: directories[token])
    boundary = Boundary(source)
    org2 = Service(Org2Store(tmp_path / "org2.sqlite3"), Org2Boundary(boundary))
    org3 = Generator(Journal(tmp_path / "org3.sqlite3"), Org3Boundary(boundary))
    store = Store(tmp_path / "orchestrator.sqlite3")
    try:
        with ExitStack() as stack:
            two = stack.enter_context(TestClient(org2_app(org2, caller_token="test-caller")))
            three = stack.enter_context(TestClient(org3_app(org3)))
            services = InProcessServices(boundary, two, three)
            app = orchestrator_app(store=store, services=services, token="test-caller", background=False)
            client = stack.enter_context(TestClient(app))
            headers = {"Authorization": "Bearer test-caller", "Idempotency-Key": "plan"}
            request = dict(task_id=boundary.task, plan_id=boundary.plan, task_revision=1,
                           description=description, requirements=[], input_files=[boundary.original],
                           file_token=access.issue("plan", boundary.plan))
            assert client.post("/api/v1/plans", json=request, headers=headers).status_code == 202
            client.portal.call(app.state.tick)
            plan = client.get("/api/v1/plans/" + boundary.plan, headers=headers).json()["data"]
            if amount is None:
                assert plan["status"] == "DRAFT" and plan["plan_hash"] is None
                insight = next(p for p in plan["subtasks"] if p["capability"] == "insight")
                assert not insight["accepted"] and insight["reason"]
                return
            assert plan["status"] == "QUOTED", plan
            assert plan["total_amount"] == amount
            boundary.order = dict(snapshot(plan), order_id=boundary.order_id, status="ESCROWED",
                                  escrow_tx_id=new_id("TX"), escrow_amount=amount)
            locked = {k: plan[k] for k in ("task_id", "plan_id", "task_revision", "description", "requirements",
                                          "input_files", "subtasks", "plan_hash", "total_amount")}
            body = dict(execution_id=new_id("EXE"), task_id=boundary.task, plan_id=boundary.plan,
                        order_id=boundary.order_id, round=1, escrow_tx_id=boundary.order["escrow_tx_id"],
                        plan=locked, input_files=[boundary.original])
            assert client.post("/api/v1/executions", json=body, headers={**headers, "Idempotency-Key": "execute"}).status_code == 202
            client.portal.call(app.state.tick)
            result = client.get("/api/v1/executions/" + body["execution_id"], headers=headers).json()["data"]
            assert result["status"] == "COMPLETED", result
            for meta in result["outputs"]:
                raw = boundary.files[meta["file_id"]][1]
                assert storage.hashlib.sha256(raw).hexdigest() == meta["sha256"]
                if meta["kind"] == "analysis":
                    assert json.loads(raw)["total_fen"] == 45000
                if meta["kind"] == "report":
                    text = "".join(page.extract_text() for page in PdfReader(BytesIO(raw)).pages)
                    assert "450.00" in text and "1" in text
            # 令牌只在内存传递，08与09的持久化数据不含授权。
            assert not any("file_token" in json.dumps(row) for row in store.all("execution"))
            assert b"file1." not in (tmp_path / "org2.sqlite3").read_bytes()
    finally:
        org3.remote.close()
        store.close()


def test_plan_grant_is_excluded_from_serialization():
    from tests.orchestrator.test_orchestrator import plan_request
    request = PlanRequest.model_validate({**plan_request(), "file_token": "sensitive-test-grant"})
    assert "file_token" not in request.model_dump()
