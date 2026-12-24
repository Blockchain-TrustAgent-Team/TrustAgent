"""01 正常验收入口。登录身份决定可读范围和签名人。"""
from typing import Literal

from fastapi import Request
from pydantic import Field
from sqlalchemy import select

from backend.app.api.common import Body, CurrentActor, IdempotencyKey, Limit, PolicyRouter, success
from backend.app.core.wiring import transaction
from backend.app.domain.common import Error, digest
from backend.app.integrations import chain
from backend.app.models import Order, Review, ReviewVote
from backend.app.repositories.common import as_dict
from backend.app.services.review_access import authorize, supervisor_scope
from backend.app.services import delivery

router = PolicyRouter()


@router.get("/reviews")
def list_reviews(request: Request, actor: CurrentActor, cursor: str | None = None, limit: Limit = 20):
    with transaction() as u:
        query = select(Review).join(Order)
        if actor.role == "CLIENT":
            query = query.where(Order.user_id == actor.user_id)
        elif actor.role == "SUPERVISOR" and actor.org_id == "ORG-004":
            query = query.where(supervisor_scope(actor))
        else:
            raise Error(403, "无权查询验收", 6001)
        if cursor:
            query = query.where(Review.review_id > cursor)
        rows = list(u.session.scalars(query.order_by(Review.review_id).limit(limit + 1)))
        return success(dict(items=[as_dict(r) for r in rows[:limit]],
                            next_cursor=rows[limit - 1].review_id if len(rows) > limit else None), request)


@router.get("/reviews/{review_id}")
def get_review(request: Request, actor: CurrentActor, review_id: str):
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, "验收不存在")
        authorize(u.session, actor, review)
        result = as_dict(review)
        result["votes"] = [as_dict(v) for v in u.session.scalars(
            select(ReviewVote).filter_by(review_id=review_id).order_by(ReviewVote.vote_id))]
        return success(result, request)


@router.get("/reviews/{review_id}/votes")
def list_votes(request: Request, actor: CurrentActor, review_id: str):
    result = get_review(request, actor, review_id).data
    return success(dict(items=result["votes"], next_cursor=None), request)


@router.get("/reviews/{review_id}/context")
def context(request: Request, actor: CurrentActor, review_id: str):
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, "验收不存在")
        authorize(u.session, actor, review)
        order = u.orders.get(review.order_id)
        task = u.tasks.get(order["task_id"])
    files = delivery.list_artifacts(order["task_id"], actor, review_id=review_id)
    return success(dict(order=order, task=task, artifacts=files["items"]), request)


class Vote(Body):
    round: int = Field(ge=1, le=2, strict=True)
    artifact_manifest_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["APPROVE", "REJECT"]
    comment: str | None = Field(default=None, max_length=4000)
    rejected_artifact_ids: list[str] | None = Field(default=None, max_length=6)


@router.post("/reviews/{review_id}/votes", status_code=202)
def submit_vote(request: Request, actor: CurrentActor, review_id: str, body: Vote, key: IdempotencyKey):
    scope = (actor.user_id, "review.vote", key)
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, "验收不存在")
        authorize(u.session, actor, review)
        saved = u.requests.claim(*scope, digest(dict(review_id=review_id, **body.model_dump())), review_id)
        if saved and "receipt" in saved:
            return success(saved["receipt"], request)
        confirmed = u.session.scalar(select(ReviewVote).filter_by(
            review_id=review_id, voter_id=actor.user_id, role=actor.role)) if saved else None
        if confirmed:
            if (review.round != body.round or review.artifact_manifest_hash != body.artifact_manifest_hash
                    or confirmed.decision != body.decision or confirmed.comment != body.comment
                    or (confirmed.rejected_artifact_ids or []) != (body.rejected_artifact_ids or [])):
                raise Error(409, "补查投票与原请求不符", 6001)
            result = dict(review_id=review_id, business_id=review_id, tx_id=confirmed.tx_id, validation_status="VALID")
            u.requests.finish(*scope, {"receipt": result})
            return success(result, request)
        if not saved:
            u.requests.finish(*scope, {"review_id": review_id}, status="PROCESSING")
    receipt = chain.submit_vote(actor, review_id, key, number=body.round,
                                manifest_hash=body.artifact_manifest_hash, decision=body.decision,
                                rejected_artifact_ids=body.rejected_artifact_ids, comment=body.comment)
    result = dict(review_id=review_id, **receipt)
    with transaction() as u:
        u.requests.finish(*scope, {"receipt": result})
    return success(result, request)
