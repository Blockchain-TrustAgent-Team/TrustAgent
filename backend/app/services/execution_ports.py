from datetime import datetime
from typing import Protocol

from backend.app.domain.common import Json
from backend.app.services.orders import OrderStore
from backend.app.services.plans import PlanRepository
from backend.app.services.ports import Requests
from backend.app.services.results import ResultRepository
from backend.app.services.tasks import TaskRepository


class ExecutionEvent(Protocol):
    event_id: str
    task_id: str
    execution_id: str | None
    event_type: str
    occurred_at: datetime
    payload: Json

    def model_dump(self, *, mode: str) -> Json: ...


class ExecutionStore(Protocol):
    def subtask(self, subtask_id: str) -> Json | None: ...
    def set_subtask(self, subtask_id: str, status: str) -> None: ...
    def first_attempt(self, root_id: str, subtask_id: str) -> Json | None: ...
    def dependency_files(
        self, order_id: str, number: int, subtask_id: str
    ) -> list[str]: ...
    def artifact_kinds(self, execution_id: str) -> set[str]: ...
    def verified_failure(self, execution_id: str, tx_id: str) -> bool: ...
    def lock_task(self, task_id: str) -> Json: ...
    def log(self, event_id: str) -> Json | None: ...
    def append_log(
        self,
        task_id: str,
        event_type: str,
        payload: Json,
        *,
        execution_id: str | None = None,
        event_id: str | None = None,
        at: datetime | None = None,
    ) -> Json: ...
    def order_id(self, execution_id: str) -> str: ...
    def root(self, order_id: str, number: int) -> Json | None: ...
    def review(self, review_id: str) -> Json | None: ...
    def reset(self, plan_id: str, subtask_ids: set[str]) -> None: ...
    def add(self, **fields) -> None: ...
    def get(self, execution_id: str) -> Json | None: ...
    def change(self, execution_id: str, **fields) -> None: ...


class ExecutionUnit(Protocol):
    requests: Requests
    executions: ExecutionStore
    results: ResultRepository
    orders: OrderStore
    tasks: TaskRepository
    plans: PlanRepository
