"""01 正常流程。复用适配层，资金和验收结论始终以有效链上记录为准。"""
import argparse
import logging
import time
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from backend.app.core.wiring import get_catalog, transaction
from backend.app.domain.common import Actor, Error, new_id
from backend.app.integrations import ai, chain, remote, worker
from backend.app.models import BlockchainTransaction, Execution, IdempotencyRequest, Order, Review, ReviewVote, User

log = logging.getLogger("trustagent.workflow")


def recover_catalog():
    """重放原本地请求，仅回查已提交的注册和调价，不创建新意图。"""
    with transaction() as u:
        rows = u.session.execute(select(IdempotencyRequest, BlockchainTransaction, User).join(
            BlockchainTransaction,
            IdempotencyRequest.response["intent_id"].astext == BlockchainTransaction.id
        ).join(User, User.user_id == IdempotencyRequest.actor_id).where(
            IdempotencyRequest.operation.in_(("RegisterAgent", "UpdateAgentPrice")),
            BlockchainTransaction.status.in_(("PENDING", "UNKNOWN"))
        )).all()
        pending = [(Actor(user.user_id, user.org_id, user.role), req.idempotency_key,
                    req.operation, dict(tx.payload)) for req, tx, user in rows]
    errors = 0
    for actor, key, operation, payload in pending:
        try:
            catalog = get_catalog()
            if operation == "RegisterAgent":
                catalog.register(actor, key, **{k: payload[k] for k in (
                    "name", "description", "capabilities", "service_key", "price")})
            else:
                catalog.reprice(actor, key, payload["agent_id"], payload["price"])
        except Error as exc:
            log.warning("服务登记 %s 待核验 HTTP %d code=%d", payload["agent_id"], exc.status, exc.code)
            errors += 1
    return len(pending), errors


def review_id_for(order_id, number=1):
    # 无须新增表。多进程、重启和回执丢失后仍使用同一编号。
    return "REV-" + str(uuid5(NAMESPACE_URL, f"trustagent/reviews/{order_id}/{number}"))


def sync_review(review_id):
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, "验收不存在")
        fields = dict(review_id=review_id, order_id=review.order_id, round=review.round,
                      artifact_manifest_hash=review.artifact_manifest_hash)
    ledger = remote.call(remote.GATEWAY, "/reviews/" + remote.segment(review_id))
    chain.same(ledger, fields)
    if ledger.get("status") not in ("OPEN", "DISPUTED", "APPROVED", "REJECTED"):
        raise Error(409, "验收状态无效", 6001)
    votes = ledger.get("votes")
    if not isinstance(votes, list):
        raise Error(409, "投票记录无效", 6001)
    roles, voters = set(), set()
    for vote in votes:
        if (not isinstance(vote, dict) or vote.get("role") not in ("CLIENT", "AI_REVIEWER", "SUPERVISOR")
                or vote.get("decision") not in ("APPROVE", "REJECT")
                or vote.get("round") != fields["round"] or not isinstance(vote.get("voter_id"), str)
                or not vote["voter_id"] or vote["role"] in roles or vote["voter_id"] in voters):
            raise Error(409, "投票身份或轮次无效", 6001)
        remote.verify_tx(vote.get("tx_id"))
        roles.add(vote["role"])
        voters.add(vote["voter_id"])
    # 先核验整份快照，再以同一事务写入，UNKNOWN 票不会计入本地。
    with transaction() as u:
        db = u.session
        order = db.get(Order, fields["order_id"])
        u.executions.lock_task(order.task_id)
        review = db.get(Review, review_id, with_for_update=True)
        if review.status in ("APPROVED", "REJECTED") and review.status != ledger["status"]:
            raise Error(409, "验收终态冲突", 6001)
        for vote in votes:
            payload = {k: vote.get(k) for k in ("voter_id", "role", "decision", "tx_id", "comment",
                                               "rejected_artifact_ids")}
            old = db.scalar(select(ReviewVote).filter_by(review_id=review_id, role=vote["role"]))
            if old:
                if any(getattr(old, k) != v for k, v in payload.items()):
                    raise Error(409, "已确认投票冲突", 6001)
            else:
                db.add(ReviewVote(vote_id=new_id("VOT"), review_id=review_id, **payload))
                u.executions.append_log(order.task_id, "VOTE_SUBMITTED",
                                        dict(review_id=review_id, **payload))
        review.status = ledger["status"]
    return ledger


def advance_order(order_id):
    """一次只推进当前阶段，下一轮重新读取状态，避免使用过期快照。"""
    with transaction() as u:
        db = u.session
        order = db.get(Order, order_id)
        if not order or order.status not in ("ESCROWED", "REVIEWING"):
            return
        status = order.status
        root = db.scalar(select(Execution).filter_by(
            order_id=order_id, round=1, parent_execution_id=None))
        root_status = root.status if root else None
        review = db.scalar(select(Review).filter_by(order_id=order_id, round=1))
        rid = review.review_id if review else review_id_for(order_id)
    if status == "ESCROWED":
        if root_status is None:
            # register_execution 再次锁定订单并校验 VALID 托管交易。
            ai.start_execution(order_id)
        elif root_status == "COMPLETED":
            # start_review 会核验全部必交成果和每笔存证。
            chain.start_review(order_id, rid, 1)
        return
    if not review:
        raise Error(409, "验收记录缺失", 6001)
    ledger = sync_review(rid)
    if ledger["status"] == "OPEN" and not any(v["role"] == "AI_REVIEWER" for v in ledger["votes"]):
        ai.request_review(rid)
    # 两票通过后的分账由合约执行。后端只回查并应用有效交易。
    chain.reconcile_terminal(order_id)


def run_once():
    catalog_count, catalog_errors = recover_catalog()
    # 回查进程可能先应用结算终态，先同步本轮票据，保留完整验收历史。
    with transaction() as u:
        reviews = list(u.session.scalars(select(Review.review_id).join(Order).where(
            Review.status.in_(("OPEN", "DISPUTED")))))
    review_errors = 0
    for rid in reviews:
        try:
            sync_review(rid)
        except Error as exc:
            log.warning("验收 %s 待核验 HTTP %d code=%d", rid, exc.status, exc.code)
            review_errors += 1
    count, errors = worker.run_once()
    with transaction() as u:
        orders = list(u.session.scalars(select(Order.order_id).where(
            Order.status.in_(("ESCROWED", "REVIEWING")))))
    for oid in orders:
        try:
            advance_order(oid)
        except Error as exc:
            log.warning("订单 %s 待处理 HTTP %d code=%d", oid, exc.status, exc.code)
            errors += 1
    return count + len(orders) + len(reviews) + catalog_count, errors + review_errors + catalog_errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    while True:
        count, errors = run_once()
        if args.once:
            print(f"本轮检查 {count} 项，待核验 {errors} 项")
            return
        time.sleep(5)


if __name__ == "__main__":
    main()
