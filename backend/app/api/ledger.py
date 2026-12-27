"""仅展示允许公开的账本字段，避免返回网关原始响应和内部参数。"""
import re

from fastapi import Request
from sqlalchemy import select

from backend.app.api.common import CurrentActor, PolicyRouter, success
from backend.app.core.wiring import transaction
from backend.app.domain.common import Error
from backend.app.integrations import remote
from backend.app.models import BlockchainTransaction, Execution, Artifact, Order, Review, ReviewVote

router = PolicyRouter(prefix="/blockchain")


@router.get("/overview")
def overview(request: Request, actor: CurrentActor):
    data = remote.call(remote.GATEWAY, "/overview")
    return success({k: v for k, v in data.items() if k in {
        "channel", "height", "block_height", "transaction_count", "peer_count", "organization_count",
    } and isinstance(v, (str, int))}, request)


@router.get("/blocks/{number}")
def block(request: Request, actor: CurrentActor, number: int):
    if not 0 <= number < 2**63:
        raise Error(422, "区块编号无效")
    data = remote.call(remote.GATEWAY, f"/blocks/{number}")
    return success({k: v for k, v in data.items() if k in {
        "number", "block_number", "block_hash", "previous_hash", "data_hash", "transaction_count",
    } and isinstance(v, (str, int))}, request)


@router.get("/transactions/{tx_id}")
def tx_detail(request: Request, actor: CurrentActor, tx_id: str):
    if not re.fullmatch(r"[0-9a-f]{64}", tx_id):
        raise Error(422, "交易编号应为 64 位小写十六进制字符")
    data = remote.transaction_status(tx_id)
    return success({k: data[k] for k in ("tx_id", "validation_status", "block_number", "tx_type")
                    if k in data and isinstance(data[k], (str, int))}, request)


def timeline(task_id, order_id, after, limit):
    if not order_id:
        return {"items": [], "next_cursor": None}
    with transaction() as u:
        db = u.session
        reviews = select(Review.review_id).where(Review.order_id == order_id)
        operations = select(BlockchainTransaction).where(
            (BlockchainTransaction.business_id == order_id)
            | BlockchainTransaction.business_id.in_(select(Execution.execution_id).filter_by(order_id=order_id))
            | BlockchainTransaction.business_id.in_(select(Artifact.artifact_id).filter_by(task_id=task_id))
            | BlockchainTransaction.business_id.in_(reviews)
            | BlockchainTransaction.business_id.in_(select(ReviewVote.vote_id).where(ReviewVote.review_id.in_(reviews)))
        ).order_by(BlockchainTransaction.created_at, BlockchainTransaction.id)
        order = db.get(Order, order_id)
        rows = db.scalars(operations.offset(after).limit(limit + 1)).all()
        items = []
        for row in rows[:limit]:
            actions = [row.tx_type]
            if row.tx_id and row.tx_id == order.settlement_tx_id:
                actions.append("ORDER_SETTLED")
            if row.tx_id and row.tx_id == order.refund_tx_id:
                actions.append("ORDER_REFUNDED")
            items.append(dict(tx_id=row.tx_id, validation_status=row.status, block_number=row.block_number,
                              actions=actions, created_at=row.created_at, business_id=row.business_id))
        return dict(items=items, next_cursor=str(after + limit) if len(rows) > limit else None)
