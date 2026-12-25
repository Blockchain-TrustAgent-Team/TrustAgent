"""当前登录身份的链上积分余额。"""
from fastapi import Request
from sqlalchemy import select, tuple_

from backend.app.api.common import CurrentActor, Limit, PolicyRouter, require_roles, success
from backend.app.core.wiring import transaction
from backend.app.domain.common import Error
from backend.app.integrations import chain
from backend.app.models import BlockchainTransaction, Order, PointTransaction
from backend.app.repositories.common import as_dict

router = PolicyRouter()


@router.get("/wallet")
@require_roles("CLIENT", "PROVIDER")
def balance(request: Request, actor: CurrentActor):
    return success(chain.wallet(actor), request)


@router.get("/wallet/transactions")
@require_roles("CLIENT", "PROVIDER")
def transactions(request: Request, actor: CurrentActor, cursor: str | None = None, limit: Limit = 20):
    wallet_id = chain.wallet_id_for(actor)
    with transaction() as u:
        query = select(PointTransaction).join(BlockchainTransaction, BlockchainTransaction.tx_id == PointTransaction.tx_id).where(
            PointTransaction.wallet_id == wallet_id, BlockchainTransaction.status == "VALID")
        if cursor:
            anchor = u.session.scalar(query.with_only_columns(PointTransaction.created_at).where(
                PointTransaction.id == cursor))
            if anchor is None:
                raise Error(422, '无效的积分流水游标')
            query = query.where(tuple_(PointTransaction.created_at, PointTransaction.id) < (anchor, cursor))
        rows = list(u.session.scalars(query.order_by(
            PointTransaction.created_at.desc(), PointTransaction.id.desc()).limit(limit + 1)))
        return success(dict(items=[as_dict(r) for r in rows[:limit]],
                            next_cursor=rows[limit - 1].id if len(rows) > limit else None), request)


@router.get("/wallet/escrows")
@require_roles("CLIENT", "PROVIDER")
def escrows(request: Request, actor: CurrentActor, cursor: str | None = None, limit: Limit = 20):
    chain.wallet_id_for(actor)
    # 提供方的积分不用于订单托管，实际收入记录在组织流水中。
    if actor.role == "PROVIDER":
        return success(dict(items=[], next_cursor=None), request)
    with transaction() as u:
        query = select(Order).join(BlockchainTransaction, BlockchainTransaction.tx_id == Order.escrow_tx_id).where(
            Order.user_id == actor.user_id, Order.status.in_(("ESCROWED", "REVISING", "REVIEWING")),
            BlockchainTransaction.status == "VALID", BlockchainTransaction.tx_type == "CreateOrderAndEscrow")
        if cursor:
            query = query.where(Order.order_id > cursor)
        rows = list(u.session.scalars(query.order_by(Order.order_id).limit(limit + 1)))
        return success(dict(items=[{k: getattr(r, k) for k in ("order_id", "escrow_amount", "status")} for r in rows[:limit]],
                            next_cursor=rows[limit - 1].order_id if len(rows) > limit else None), request)
