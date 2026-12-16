from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.app.api.common import Body, Buyer, IdempotencyKey, success
from backend.app.core.wiring import get_orders
from backend.app.domain.plans import MAX_POINTS
from backend.app.services.orders import Orders
from shared.schemas.http import Response

router = APIRouter()
UseOrders = Annotated[Orders, Depends(get_orders)]


class Confirm(Body):
    plan_id: str = Field(min_length=1, max_length=64)
    plan_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    total_amount: int = Field(strict=True, ge=0, le=MAX_POINTS)


class Receipt(BaseModel):
    task_id: str
    order_id: str
    status: Literal["CONFIRMING"]


@router.post("/tasks/{task_id}/confirm", status_code=202)
def confirm(
    task_id: str,
    body: Confirm,
    actor: Buyer,
    key: IdempotencyKey,
    orders: UseOrders,
    request: Request,
) -> Response[Receipt]:
    return success(orders.confirm(actor, key, task_id, **body.model_dump()), request)
