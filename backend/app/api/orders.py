from datetime import datetime
from typing import Annotated, Literal

from fastapi import Depends, Request
from pydantic import BaseModel, Field

from backend.app.api.common import (
    Body,
    CurrentActor,
    IdempotencyKey,
    PolicyRouter,
    require_roles,
    success,
)
from backend.app.core.wiring import get_orders
from backend.app.domain.plans import MAX_POINTS
from backend.app.services.orders import Orders
from shared.constants.status import OrderStatus, TransactionStatus
from shared.schemas.http import Response

router = PolicyRouter()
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
@require_roles("CLIENT")
def confirm(
    task_id: str,
    body: Confirm,
    actor: CurrentActor,
    key: IdempotencyKey,
    orders: UseOrders,
    request: Request,
) -> Response[Receipt]:
    return success(orders.confirm(actor, key, task_id, **body.model_dump()), request)


class LockedItem(BaseModel):
    subtask_id: str
    agent_id: str
    org_id: str
    price: int
    capability: str
    dependencies: list[str]


class OrderDetails(BaseModel):
    order_id: str
    task_id: str
    user_id: str
    plan_id: str
    task_revision: int
    plan_hash: str
    requirements_hash: str
    input_hashes: list[str]
    total_amount: int
    escrow_amount: int
    status: OrderStatus | Literal["CONFIRMING", "INVALID"]
    validation_status: TransactionStatus
    escrow_tx_id: str | None
    settlement_tx_id: str | None
    settled_at: datetime | None
    refund_tx_id: str | None
    refund_reason: str | None
    items: list[LockedItem]


@router.get("/orders/{order_id}")
@require_roles("CLIENT")
def get_order(
    order_id: str, actor: CurrentActor, orders: UseOrders, request: Request
) -> Response[OrderDetails]:
    return success(orders.get(actor, order_id), request)
