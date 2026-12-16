from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.ports import Requests
from backend.app.services.tasks import TaskRepository, owned_task


class PlanRepository(Protocol):
    def latest(self, task_id: str) -> Json | None: ...
    def start(self, draft: Json) -> None: ...


class PlansUnit(Protocol):
    plans: PlanRepository
    tasks: TaskRepository
    requests: Requests


def _inputs(task: Json) -> Json:
    return {
        field: task[field] for field in ("description", "requirements", "input_files")
    }


class Plans:
    def __init__(self, uow: Callable[[], AbstractContextManager[PlansUnit]]):
        self.uow = uow

    def request(self, actor: Actor, key: str, task_id: str, revision: int) -> Json:
        with self.uow() as u:
            task = owned_task(u.tasks, actor, task_id, lock=True)
            scope = (actor.user_id, "task.plan", key)
            plan_id = new_id("PLN")
            request_hash = digest({"task_id": task_id, "revision": revision})
            replay = u.requests.claim(*scope, request_hash, plan_id)
            if replay is not None:
                return replay
            previous = u.plans.latest(task_id)
            # 托管无效后任务已回到 PLANNING，只有上一版已失效才可重新发起。
            retry = (
                task["status"] == "PLANNING"
                and previous
                and previous["status"] == "SUPERSEDED"
            )
            if (
                type(revision) is not int
                or revision != task["revision"]
                or (task["status"] not in ("DRAFT", "QUOTED") and not retry)
            ):
                raise Error(409, "任务版本或状态已变更")
            u.tasks.supersede(task_id)
            u.plans.start(
                {
                    "task_id": task_id,
                    "task_revision": revision,
                    "plan_id": plan_id,
                    "version": previous["version"] + 1 if previous else 1,
                    "status": "DRAFT",
                    "total_amount": 0,
                    "plan_content": {**_inputs(task), "subtasks": []},
                }
            )
            u.tasks.set_status(task_id, "PLANNING")
            receipt = {"task_id": task_id, "plan_id": plan_id, "status": "PLANNING"}
            u.requests.finish(*scope, receipt)
            return receipt
