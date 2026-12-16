from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.ports import Requests


class TaskRepository(Protocol):
    def page(self, user_id: str, cursor: str | None, limit: int) -> Json: ...
    def create(self, fields: Json) -> None: ...
    def bind_inputs(self, task_id: str, owner_id: str, file_ids: list[str]) -> None: ...
    def get(self, task_id: str, lock: bool = False) -> Json: ...
    def set_status(self, task_id: str, status: str) -> None: ...


class TasksUnit(Protocol):
    tasks: TaskRepository
    requests: Requests


class Tasks:
    def __init__(self, uow: Callable[[], AbstractContextManager[TasksUnit]]):
        self.uow = uow

    def create(
        self,
        actor: Actor,
        key: str,
        *,
        title: str,
        description: str,
        task_type: str,
        requirements: list[str],
        file_ids: list[str],
        deadline: datetime | None = None,
    ) -> Json:
        actor.require("CLIENT")
        if not file_ids or len(file_ids) != len(set(file_ids)):
            raise Error(422, "请提供不重复的输入文件", 7001)
        if deadline is not None:
            if deadline.tzinfo is None:
                raise Error(422, "截止时间需要包含时区")
            deadline = deadline.astimezone(UTC)
        fields = {
            "title": title,
            "description": description,
            "task_type": task_type,
            "requirements": requirements,
            "input_file_ids": file_ids,
        }
        fingerprint = digest(
            {**fields, "deadline": deadline.isoformat() if deadline else None}
        )
        scope = (actor.user_id, "task.create", key)
        task_id = new_id("TSK")
        with self.uow() as u:
            previous = u.requests.claim(*scope, fingerprint, task_id)
            if previous is not None:
                return previous
            u.tasks.create(
                dict(
                    **fields,
                    task_id=task_id,
                    user_id=actor.user_id,
                    status="DRAFT",
                    revision=1,
                    deadline=deadline,
                )
            )
            u.tasks.bind_inputs(task_id, actor.user_id, file_ids)
            result = u.tasks.get(task_id)
            u.requests.finish(*scope, result)
            return result

    def page(self, actor: Actor, cursor: str | None, limit: int) -> Json:
        actor.require("CLIENT")
        with self.uow() as u:
            return u.tasks.page(actor.user_id, cursor, limit)

    def get(self, actor: Actor, task_id: str) -> Json:
        with self.uow() as u:
            return owned_task(u.tasks, actor, task_id)


def owned_task(
    repo: TaskRepository, actor: Actor, task_id: str, lock: bool = False
) -> Json:
    actor.require("CLIENT")
    task = repo.get(task_id, lock=lock)
    if task["user_id"] != actor.user_id:
        raise Error(403, "无权访问该任务", 1003)
    return task
