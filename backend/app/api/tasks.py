from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import AwareDatetime, BaseModel, Field

from backend.app.api.common import Body, Buyer, IdempotencyKey, Limit, Page, success
from backend.app.core.wiring import get_tasks
from backend.app.services.tasks import Tasks
from shared.schemas.http import Response

router = APIRouter()
UseTasks = Annotated[Tasks, Depends(get_tasks)]
Text = Annotated[str, Field(pattern=r"\S", max_length=10000)]
Requirements = Annotated[list[Text], Field(max_length=100)]


class InputFile(Body):
    file_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class CreateTask(Body):
    title: str = Field(max_length=200, pattern=r"\S")
    description: Text
    task_type: str = Field(max_length=32, pattern=r"^[A-Z][A-Z0-9_]*$")
    requirements: Requirements
    input_files: list[InputFile] = Field(min_length=1, max_length=100)
    deadline: AwareDatetime | None = None


class InputDetails(InputFile):
    filename: str
    sha256: str


class TaskDetails(BaseModel):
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


@router.post("/tasks", status_code=201)
def create_task(
    body: CreateTask,
    actor: Buyer,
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
def list_tasks(
    actor: Buyer,
    tasks: UseTasks,
    request: Request,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Response[Page[TaskDetails]]:
    return success(tasks.page(actor, cursor, limit), request)


@router.get("/tasks/{task_id}")
def get_task(
    task_id: str, actor: Buyer, tasks: UseTasks, request: Request
) -> Response[TaskDetails]:
    return success(tasks.get(actor, task_id), request)


class EditTask(Body):
    revision: int = Field(ge=1, strict=True)
    description: Text
    requirements: Requirements


@router.patch("/tasks/{task_id}")
def edit_task(
    task_id: str,
    body: EditTask,
    actor: Buyer,
    key: IdempotencyKey,
    tasks: UseTasks,
    request: Request,
) -> Response[TaskDetails]:
    return success(tasks.edit(actor, key, task_id, **body.model_dump()), request)


class CancelTask(Body):
    reason: Text


@router.post("/tasks/{task_id}/cancel")
def cancel_task(
    task_id: str,
    body: CancelTask,
    actor: Buyer,
    key: IdempotencyKey,
    tasks: UseTasks,
    request: Request,
) -> Response[TaskDetails]:
    return success(tasks.cancel(actor, key, task_id, body.reason), request)
