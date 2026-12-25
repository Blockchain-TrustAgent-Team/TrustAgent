"""04→08 的实际请求构造和报告授权接缝；不声明 PostgreSQL 集成通过。"""
import pytest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.integrations import ai
from backend.app.domain.common import Error
from ai.orchestrator.models import ExecuteRequest, ReviseRequest
from tests.orchestrator.test_orchestrator import FakeServices, plan_request, run
from ai.orchestrator.planner import Planner


def test_backend_dispatches_valid_persisted_plan(monkeypatch):
    service = FakeServices()
    plan = run(Planner(service).generate(plan_request("只清洗")))
    body = service.bind(plan)
    executions = Mock()
    executions.register_execution.return_value = dict(
        execution_id=body.execution_id, dispatch=True
    )
    monkeypatch.setattr(ai, "get_executions", lambda: executions)
    unit = Mock()
    unit.session.get.return_value = SimpleNamespace(parent_execution_id=None, status="PENDING", round=1,
        order_id=body.order_id, metrics=dict(dispatch_request=dict(path="/executions", body=body.model_dump())))
    unit.results.lock.return_value = dict(order=dict(status="ESCROWED", escrow_tx_id=body.escrow_tx_id),
                                         tx=dict(status="VALID", tx_id=body.escrow_tx_id))
    monkeypatch.setattr(ai, "transaction", lambda: nullcontext(unit))

    received = []

    def call(service_name, path, *, body, key):
        parsed = ExecuteRequest.model_validate(body)
        received.append(parsed)
        assert key == parsed.execution_id and path == "/executions"
        return {"execution_id": parsed.execution_id, "status": "PENDING"}

    monkeypatch.setattr(ai.remote, "call", call)
    ai.start_execution(body.order_id)
    assert received == [body]
    executions.acknowledge_execution.assert_called_once_with(body.execution_id)


def test_revise_accepts_backend_created_root_id():
    parsed = ReviseRequest(execution_id="EXE-backend-root", review_id="REV-first", round=2,
                           subtask_ids=["SUB-clean"], reason="免费重做")
    assert parsed.execution_id == "EXE-backend-root"


def test_backend_authorizes_report_change_log():
    from backend.app.services.execution_events import _inputs
    repo = Mock()
    repo.subtask.return_value = {"status": "COMPLETED"}
    repo.dependency_files.return_value = ["FIL-analysis"]
    repo.report_change_log.return_value = "FIL-changes"
    unit = SimpleNamespace(executions=repo)
    root = dict(order_id="ORD-one", round=1)
    sub = dict(plan_id="PLN-one", capability="report", dependencies=["SUB-analysis"])
    payload = dict(input_files=["FIL-analysis", "FIL-changes"])
    assert _inputs(unit, {}, root, sub, payload) == payload["input_files"]
    repo.report_change_log.assert_called_once_with("ORD-one", 1, "PLN-one")
    with pytest.raises(Error) as denied:
        _inputs(unit, {}, root, dict(sub, capability="visualization"), payload)
    assert denied.value.status == 403
