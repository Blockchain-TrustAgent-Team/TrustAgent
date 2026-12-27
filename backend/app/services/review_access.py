"""监督员只能读取分歧验收及本人已参与验收的资料。"""
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import aliased

from backend.app.domain.common import Error
from backend.app.models import Order, Review, ReviewVote


def supervisor_scope(actor, review=Review):
    return or_(review.status == "DISPUTED", exists(select(ReviewVote.vote_id).where(
        ReviewVote.review_id == review.review_id, ReviewVote.role == "SUPERVISOR",
        ReviewVote.voter_id == actor.user_id)))


def supervisor_history_scope(actor):
    """仅将有权处理的争议订单扩展为同订单历史读取，不扩展投票权限。"""
    anchor = aliased(Review)
    return Review.order_id.in_(select(anchor.order_id).where(supervisor_scope(actor, anchor)))


def authorize(db, actor, review, *, history=False):
    order = db.get(Order, review.order_id)
    if actor.role == "CLIENT" and order.user_id == actor.user_id:
        return
    if actor.role == "SUPERVISOR" and actor.org_id == "ORG-004" and db.scalar(
        select(Review.review_id).where(Review.review_id == review.review_id,
            supervisor_history_scope(actor) if history else supervisor_scope(actor))
    ):
        return
    raise Error(403, "无权访问本轮验收", 6001)
