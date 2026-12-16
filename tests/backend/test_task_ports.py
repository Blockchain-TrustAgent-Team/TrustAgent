"""T10：独立验证 HTTP 参数映射和不依赖数据库的用例行为。"""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import Request

from backend.app.api.tasks import CreateTask, create_task
from backend.app.domain.common import Actor
from backend.app.services.ports import Requests
from backend.app.services.tasks import Tasks

BUYER = Actor(user_id="USR-001", org_id="ORG-001", role="CLIENT")
FIELDS = {
    "title": "汇总",
    "description": "按月统计",
    "task_type": "DATA_ANALYSIS",
    "requirements": ["输出各月销售额"],
}


def test_publish_handler_maps_file_references():
    request = Request({"type": "http"})
    request.state.request_id = "REQ-1"
    body = CreateTask(
        **FIELDS, input_files=[{"file_id": "FIL-2"}, {"file_id": "FIL-1"}]
    )
    service = Mock(spec=Tasks)
    service.create.return_value = {"task_id": "TSK-1"}
    response = create_task(body, BUYER, "key", service, request)
    service.create.assert_called_once_with(
        BUYER, "key", **FIELDS, deadline=None, file_ids=["FIL-2", "FIL-1"]
    )
    assert response.request_id == "REQ-1" and response.data == {"task_id": "TSK-1"}


class MemoryTasks:
    def __init__(self):
        self.rows = {}

    def create(self, fields):
        self.rows[fields["task_id"]] = fields

    def bind_inputs(self, task_id, owner_id, file_ids):
        assert self.rows[task_id]["user_id"] == owner_id
        assert self.rows[task_id]["input_file_ids"] == file_ids

    def get(self, task_id, lock=False):
        return self.rows[task_id].copy()


def test_publish_with_memory_repository():
    requests = Mock(spec=Requests)
    requests.claim.return_value = None
    unit = SimpleNamespace(tasks=MemoryTasks(), requests=requests)
    service = Tasks(lambda: nullcontext(unit))
    result = service.create(BUYER, "key", **FIELDS, file_ids=["FIL-2", "FIL-1"])
    assert result["user_id"] == BUYER.user_id
    assert result["revision"] == 1 and result["status"] == "DRAFT"
    assert result["input_file_ids"] == ["FIL-2", "FIL-1"]
    requests.finish.assert_called_once_with(BUYER.user_id, "task.create", "key", result)
