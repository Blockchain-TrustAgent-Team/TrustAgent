from typing import Annotated

from fastapi import Depends, Request
from pydantic import BaseModel, Field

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
from backend.app.api.tasks import InputDetails
from backend.app.core.wiring import get_plans
from backend.app.services.plans import Plans
from backend.app.services.quotes import Proposal
from shared.schemas.http import Response

router = PolicyRouter()
Planning = Annotated[Plans, Depends(get_plans)]


class PlanRequest(Body):
    revision: int = Field(strict=True, ge=1)


class PlanReceipt(BaseModel):
    task_id: str
    plan_id: str
    status: str


@router.post("/tasks/{task_id}/plan", status_code=202)
@require_roles("CLIENT")
def request_plan(
    task_id: str,
    body: PlanRequest,
    actor: CurrentActor,
    key: IdempotencyKey,
    plans: Planning,
    request: Request,
) -> Response[PlanReceipt]:
    return success(plans.request(actor, key, task_id, body.revision), request)


class PlanDetails(PlanReceipt):
    reason: str | None = None
    task_revision: int
    version: int
    description: str
    requirements: list[str]
    input_files: list[InputDetails]
    plan_hash: str | None
    total_amount: int
    subtasks: list[Proposal]


class SubtaskDetails(Proposal):
    plan_id: str
    status: str


@router.get("/tasks/{task_id}/plans")
@require_roles("CLIENT")
def list_plans(
    task_id: str,
    actor: CurrentActor,
    plans: Planning,
    request: Request,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Response[Page[PlanDetails]]:
    return success(plans.page(actor, task_id, cursor, limit), request)


@router.get("/tasks/{task_id}/subtasks")
@require_roles("CLIENT")
def list_subtasks(
    task_id: str,
    actor: CurrentActor,
    plans: Planning,
    request: Request,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Response[Page[SubtaskDetails]]:
    return success(plans.subtasks(actor, task_id, cursor, limit), request)
