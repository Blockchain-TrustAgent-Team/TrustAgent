"""04→08 的实际请求构造和报告授权接缝；不声明 PostgreSQL 集成通过。"""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.integrations import ai
from backend.app.models import Order, Task, TaskPlan
from ai.orchestrator.models import ExecuteRequest, ReviseRequest
from tests.orchestrator.test_orchestrator import FakeServices, plan_request, run
from ai.orchestrator.planner import Planner


def test_backend_constructs_valid_locked_plan(monkeypatch):
    service = FakeServices()
    plan = run(Planner(service).generate(plan_request("只清洗")))
    body = service.bind(plan)
    task = SimpleNamespace(task_id=body.task_id, status="ESCROWED")
    order = SimpleNamespace(order_id=body.order_id, plan_id=body.plan_id, status="ESCROWED", escrow_tx_id=body.escrow_tx_id)
    saved = SimpleNamespace(plan_content={k: plan[k] for k in ("description", "requirements", "input_files", "subtasks")},
                            task_revision=1, plan_hash=plan["plan_hash"], total_amount=plan["total_amount"])
    db = Mock()
    db.get.side_effect = lambda kind, *args, **kwargs: {Task: task, Order: order, TaskPlan: saved}[kind]
    db.scalar.return_value = None
    unit = SimpleNamespace(session=db, orders=Mock(), tasks=Mock())
    unit.orders.get.return_value = dict(body.model_dump(), status="ESCROWED", validation_status="VALID")
    unit.tasks.get.return_value = {"input_files": body.model_dump()["input_files"]}

    @contextmanager
    def transaction():
        yield unit

    received = []

    def call(service_name, path, *, body, key):
        parsed = ExecuteRequest.model_validate(body)
        received.append(parsed)
        assert key == parsed.execution_id and path == "/executions"
        return {"execution_id": parsed.execution_id, "status": "PENDING"}

    monkeypatch.setattr(ai, "transaction", transaction)
    monkeypatch.setattr(ai.remote, "call", call)
    monkeypatch.setattr(ai, "acknowledge", lambda eid: None)
    ai.start_execution(body.order_id)
    assert len(received) == 1


def test_revise_accepts_backend_created_root_id():
    parsed = ReviseRequest(execution_id="EXE-backend-root", review_id="REV-first", round=2,
                           subtask_ids=["SUB-clean"], reason="免费重做")
    assert parsed.execution_id == "EXE-backend-root"


def test_backend_authorizes_report_change_log():
    from backend.app.models import Execution, Subtask
    from backend.app.services.progress import _start
    from datetime import datetime, UTC
    root = SimpleNamespace(order_id="ORD-one", parent_execution_id=None, execution_id="EXE-root", status="RUNNING", round=1)
    order = SimpleNamespace(task_id="TSK-one", plan_id="PLN-one", order_id="ORD-one", status="ESCROWED")
    report = SimpleNamespace(subtask_id="SUB-report", plan_id="PLN-one", agent_id="AGT-report",
                             capability="report", dependencies=["SUB-analysis", "SUB-chart"])
    db = Mock()

    def get(kind, identity):
        if kind is Execution:
            return root if identity == "EXE-root" else None
        if kind is Order:
            return order
        if kind is Subtask:
            return report if identity == "SUB-report" else SimpleNamespace(status="COMPLETED")

    db.get.side_effect = get
    db.scalar.side_effect = [SimpleNamespace(status="COMPLETED", execution_id="EXE-analysis"),
                             SimpleNamespace(status="COMPLETED", execution_id="EXE-chart"),
                             SimpleNamespace(status="COMPLETED", subtask_id="SUB-clean"), "FIL-changes"]
    db.scalars.return_value.all.side_effect = [["FIL-analysis"], ["FIL-chart"]]
    task = SimpleNamespace(task_id="TSK-one")
    payload = dict(parent_execution_id="EXE-root", subtask_id="SUB-report", agent_id="AGT-report", round=1, attempt=1,
                   input_files=["FIL-analysis", "FIL-chart", "FIL-changes"])
    _start(db, task, "EXE-report", payload, datetime.now(UTC))
    child = db.add.call_args.args[0]
    assert child.metrics["inputs"] == payload["input_files"]
