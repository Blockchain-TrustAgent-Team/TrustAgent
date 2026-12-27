from datetime import datetime
from typing import Annotated

from fastapi import Depends, Request
from pydantic import AwareDatetime, BaseModel, Field

from backend.app.api.common import (
    Body,
    CurrentActor,
    IdempotencyKey,
    Limit,
    Page,
    PolicyRouter,
    require_roles,
    success,
)
from backend.app.core.wiring import get_tasks
from backend.app.services.tasks import Tasks
from shared.schemas.http import Response

router = PolicyRouter()
UseTasks = Annotated[Tasks, Depends(get_tasks)]
Text = Annotated[str, Field(pattern=r"\S", max_length=10000)]
Requirements = Annotated[list[Text], Field(max_length=100)]


class InputFile(Body):
    file_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class CreateTask(Body):
    title: str = Field(max_length=200, pattern=r"\S")
    description: Text
    task_type: str = Field(default='GENERAL', max_length=32, pattern=r"^[A-Z][A-Z0-9_]*$")
    requirements: Requirements
    input_files: list[InputFile] = Field(default_factory=list, max_length=10)
    deadline: AwareDatetime | None = None


class InputDetails(InputFile):
    filename: str
    sha256: str


class RevisionWait(BaseModel):
    code: str
    since: AwareDatetime
    checked_at: AwareDatetime


class TaskDetails(BaseModel):
    revision_wait: RevisionWait | None = None
    order_id: str | None = None
    current_review_id: str | None = None
    task_id: str
    user_id: str
    title: str
    description: str
    task_type: str
    requirements: list[str]
    input_files: list[InputDetails]
    deadline: datetime | None
    revision: int
    status: str
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime
    planning_reason: str | None = None


@router.post("/tasks", status_code=201)
@require_roles("CLIENT")
def create_task(
    body: CreateTask,
    actor: CurrentActor,
    key: IdempotencyKey,
    tasks: UseTasks,
    request: Request,
) -> Response[TaskDetails]:
    data = tasks.create(
        actor,
        key,
        file_ids=[file.file_id for file in body.input_files],
        **body.model_dump(exclude={"input_files"}),
    )
    return success(data, request)


@router.get("/tasks")
@require_roles("CLIENT")
def list_tasks(
    actor: CurrentActor,
    tasks: UseTasks,
    request: Request,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Response[Page[TaskDetails]]:
    return success(tasks.page(actor, cursor, limit), request)


@router.get("/tasks/{task_id}")
@require_roles("CLIENT")
def get_task(
    task_id: str, actor: CurrentActor, tasks: UseTasks, request: Request
) -> Response[TaskDetails]:
    return success(tasks.get(actor, task_id), request)


class EditTask(Body):
    revision: int = Field(ge=1, strict=True)
    description: Text
    requirements: Requirements
    input_files: list[InputFile] | None = Field(default=None, max_length=10)


@router.patch("/tasks/{task_id}")
@require_roles("CLIENT")
def edit_task(
    task_id: str,
    body: EditTask,
    actor: CurrentActor,
    key: IdempotencyKey,
    tasks: UseTasks,
    request: Request,
) -> Response[TaskDetails]:
    return success(tasks.edit(actor, key, task_id,
        file_ids=None if body.input_files is None else [f.file_id for f in body.input_files],
        **body.model_dump(exclude={'input_files'})), request)


class CancelTask(Body):
    reason: Text


@router.post("/tasks/{task_id}/cancel")
@require_roles("CLIENT")
def cancel_task(
    task_id: str,
    body: CancelTask,
    actor: CurrentActor,
    key: IdempotencyKey,
    tasks: UseTasks,
    request: Request,
) -> Response[TaskDetails]:
    return success(tasks.cancel(actor, key, task_id, body.reason), request)
