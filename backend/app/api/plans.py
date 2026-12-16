from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.app.api.common import Body, Buyer, IdempotencyKey, success
from backend.app.core.wiring import get_plans
from backend.app.services.plans import Plans
from shared.schemas.http import Response

router = APIRouter()
Planning = Annotated[Plans, Depends(get_plans)]


class PlanRequest(Body):
    revision: int = Field(strict=True, ge=1)


class PlanReceipt(BaseModel):
    task_id: str
    plan_id: str
    status: str


@router.post("/tasks/{task_id}/plan", status_code=202)
def request_plan(
    task_id: str,
    body: PlanRequest,
    actor: Buyer,
    key: IdempotencyKey,
    plans: Planning,
    request: Request,
) -> Response[PlanReceipt]:
    return success(plans.request(actor, key, task_id, body.revision), request)
