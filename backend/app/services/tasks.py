from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.audit import audit
from backend.app.services.decorators import Scope, idempotent, transactional
from backend.app.services.ports import Requests


class TaskRepository(Protocol):
    def has_order_or_pending(self, task_id: str) -> bool: ...
    def cancel(self, task_id: str, reason: str) -> None: ...
    def revise(
        self, task_id: str, description: str, requirements: list[str], file_ids: list[str] | None = None
    ) -> None: ...
    def supersede(self, task_id: str) -> None: ...
    def page(self, user_id: str, cursor: str | None, limit: int) -> Json: ...
    def create(self, fields: Json) -> None: ...
    def get(self, task_id: str, lock: bool = False) -> Json: ...
    def set_status(self, task_id: str, status: str) -> None: ...


class FileBinding(Protocol):
    """在创建任务的同一事务中校验并绑定文件，失败时抛出业务异常。"""

    def bind_inputs(self, task_id: str, owner_id: str, file_ids: list[str]) -> None: ...


class TasksUnit(Protocol):
    tasks: TaskRepository
    files: FileBinding
    requests: Requests


class Tasks:
    def __init__(self, uow: Callable[[], AbstractContextManager[TasksUnit]]):
        self.uow = uow

    @audit("task.create")
    @transactional
    def create(
        self,
        u: TasksUnit,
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
        if len(file_ids) != len(set(file_ids)):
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
        scope = Scope(actor.user_id, "task.create", key)
        task_id = new_id("TSK")

        @idempotent(u.requests, scope, fingerprint, task_id)
        def publish() -> Json:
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
            u.files.bind_inputs(task_id, actor.user_id, file_ids)
            return u.tasks.get(task_id)

        return publish()

    @transactional
    def page(self, u: TasksUnit, actor: Actor, cursor: str | None, limit: int) -> Json:
        actor.require("CLIENT")
        return u.tasks.page(actor.user_id, cursor, limit)

    @transactional
    def get(self, u: TasksUnit, actor: Actor, task_id: str) -> Json:
        return owned_task(u.tasks, actor, task_id)

    @audit("task.edit")
    @transactional
    def edit(
        self,
        u: TasksUnit,
        actor: Actor,
        key: str,
        task_id: str,
        revision: int,
        description: str,
        requirements: list[str],
        file_ids: list[str] | None = None,
    ) -> Json:
        scope = Scope(actor.user_id, "task.edit", key)
        if file_ids is not None and len(file_ids) != len(set(file_ids)):
            raise Error(422, '附件不能重复', 7001)
        fingerprint = digest(
            {
                "task_id": task_id,
                "revision": revision,
                "description": description,
                "requirements": requirements,
                **({'file_ids': file_ids} if file_ids is not None else {}),
            }
        )
        task = owned_task(u.tasks, actor, task_id, lock=True)

        @idempotent(u.requests, scope, fingerprint, task_id)
        def revise() -> Json:
            if (
                task["status"] not in {"DRAFT", "QUOTED"}
                or task["revision"] != revision
            ):
                raise Error(409, "任务状态或版本已变化")
            if file_ids is not None:
                u.files.bind_inputs(task_id, actor.user_id, file_ids)
                u.tasks.revise(task_id, description, requirements, file_ids)
            else:
                u.tasks.revise(task_id, description, requirements)
            u.tasks.supersede(task_id)
            return u.tasks.get(task_id)

        return revise()

    @audit("task.cancel")
    @transactional
    def cancel(
        self, u: TasksUnit, actor: Actor, key: str, task_id: str, reason: str
    ) -> Json:
        scope = Scope(actor.user_id, "task.cancel", key)
        fingerprint = digest({"task_id": task_id, "reason": reason})
        task = owned_task(u.tasks, actor, task_id, lock=True)

        @idempotent(u.requests, scope, fingerprint, task_id)
        def cancel_task() -> Json:
            if task["status"] not in {
                "DRAFT",
                "QUOTED",
                "PLANNING",
            } or u.tasks.has_order_or_pending(task_id):
                raise Error(409, "任务当前不可取消")
            u.tasks.cancel(task_id, reason)
            u.tasks.supersede(task_id)
            return u.tasks.get(task_id)

        return cancel_task()


def owned_task(
    repo: TaskRepository, actor: Actor, task_id: str, lock: bool = False
) -> Json:
    actor.require("CLIENT")
    task = repo.get(task_id, lock=lock)
    if task["user_id"] != actor.user_id:
        raise Error(403, "无权访问该任务", 1003)
    return task
