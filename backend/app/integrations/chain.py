"""供 01 的编排调用。外部 I/O 在事务外，积分变动统一交由 03 的 Results 应用。"""
from sqlalchemy import select

from backend.app.core.wiring import get_results, transaction
from backend.app.domain.common import Error, digest, new_id
from backend.app.integrations import remote
from backend.app.integrations.remote import GATEWAY, segment
from backend.app.models import Artifact, BlockchainTransaction, Execution, File, Order, Task
from backend.app.services.results import VerifiedResult


def same(row, fields):
    if any(k not in row or row[k] != v or type(row[k]) is not type(v) for k, v in fields.items()):
        raise Error(409, "链上记录与业务不符", 5002)


def escrow(order_id):
    # 先校验本机配置，避免未配置时消耗唯一的一次 DISPATCH。
    with transaction() as u:
        order = u.session.get(Order, order_id)
        if not order or order.status != "CONFIRMING":
            return None
        actor = order.user_id
    remote.secret("BLOCKCHAIN_GATEWAY_TOKEN")
    remote.service_url(GATEWAY)
    remote.credential(actor)
    results = get_results()
    intent = results.claim(order_id)
    if not intent:
        return None
    snap, tx_id = intent["snapshot"], intent["tx_id"]
    base = {k: snap[k] for k in ("order_id", "task_id", "plan_hash", "total_amount")}
    def apply(status, block=None, cleared=False):
        results.apply(VerifiedResult(**base, action="ESCROW", validation_status=status,
                                     tx_id=tx_id, block_number=block, no_valid_order=cleared))
        return status
    try:
        if intent["action"] == "DISPATCH":
            ack = remote.call(GATEWAY, "/orders", body=snap, key=intent["key"],
                              trace=intent["request_id"], user=actor)
            same(ack, {"business_id": order_id})
            tx_id = remote.receipt_id(ack, order_id)
        if not tx_id:
            found = remote.call(GATEWAY, "/tasks/" + segment(snap["task_id"]) + "/order")
            same(found, {"order_id": order_id})
            tx_id = found.get("escrow_tx_id")
            if not tx_id:
                return apply("UNKNOWN")
        tx = remote.business_transaction(tx_id, order_id, "CreateOrderAndEscrow", actor)
        tx_id = tx["tx_id"]
        state, block = tx["validation_status"], tx.get("block_number")
        if state == "VALID":
            order = remote.call(GATEWAY, "/orders/" + segment(order_id))
            same(order, dict(base, user_id=actor, escrow_tx_id=tx_id))
            if order.get("status") not in ("ESCROWED", "REVIEWING", "REVISING", "SETTLED", "REFUNDED"):
                return apply("UNKNOWN")
            if order["status"] == "ESCROWED":
                same(order, {"escrow_amount": snap["total_amount"]})
        elif state == "INVALID":
            same(tx, {"business_id": order_id, "tx_type": "CreateOrderAndEscrow"})
            check = remote.call(GATEWAY, "/tasks/" + segment(snap["task_id"]) + "/order")
            # 空响应、404 和超时均不得推断没有生效订单。
            return apply(state, block, check.get("no_valid_order") is True
                         and check.get("task_id") == snap["task_id"] and not check.get("order_id"))
        return apply(state, block)
    except Error as exc:
        if exc.status not in (404, 503):
            raise
        return apply("UNKNOWN")


def reconcile_terminal(order_id):
    with transaction() as u:
        local = u.orders.get(order_id)
        if not local or local["status"] not in ("ESCROWED", "REVIEWING", "REVISING"):
            return False
    base = {k: local[k] for k in ("order_id", "task_id", "plan_hash", "total_amount")}
    path = "/orders/" + segment(order_id)
    order = remote.call(GATEWAY, path)
    same(order, dict(base, escrow_tx_id=local["escrow_tx_id"], user_id=local["user_id"]))
    if order.get("status") not in ("SETTLED", "REFUNDED"):
        return False
    same(order, {"escrow_amount": 0})
    if order["status"] == "SETTLED":
        tx_id = order.get("settlement_tx_id")
        settlement = remote.call(GATEWAY, path + "/settlement")
        same(settlement, {"order_id": order_id, "settlement_tx_id": tx_id,
                          "total_amount": base["total_amount"], "status": "SETTLED"})
        lines = settlement.get("distributions")
        if not isinstance(lines, list) or not all(isinstance(i, dict) and isinstance(i.get("org_id"), str)
                                                  and type(i.get("amount")) is int for i in lines):
            raise Error(409, "分账明细无效", 5002)
        shares = {i["org_id"]: i["amount"] for i in lines}
        if len(shares) != len(lines):
            raise Error(409, "分账组织重复", 5002)
        extra = dict(action="SETTLE", distributions=shares)
    else:
        tx_id = order.get("refund_tx_id")
        extra = dict(action="REFUND", refund_reason=order.get("refund_reason"))
    tx = remote.verify_tx(tx_id)
    return get_results().apply(VerifiedResult(**base, validation_status="VALID", tx_id=tx_id,
                                              block_number=tx.get("block_number"), **extra))


def record(db, tx, operation, business_id, fields):
    existing = db.scalar(select(BlockchainTransaction).filter_by(tx_id=tx["tx_id"]))
    if existing:
        # 同一笔第二次失败交易也可能先被退款回查登记为订单动作。
        # 此处已经核对链上失败业务键，补回执行索引并保留原退款信息。
        if (operation == existing.tx_type == "RecordFailure" and existing.status == "VALID"
                and business_id == fields.get("execution_id")
                and existing.business_id == fields.get("order_id")
                and (existing.payload or {}).get("refund_tx_id") == tx["tx_id"]):
            existing.business_id = business_id
        if (existing.status != "VALID" or existing.business_id != business_id
                or existing.tx_type != operation):
            raise Error(409, "交易已关联其他操作", 5002)
        return False
    db.add(BlockchainTransaction(id=new_id("BTX"), business_id=business_id, tx_type=operation,
                                 request_id=new_id("REQ"), request_hash=digest(fields),
                                 tx_id=tx["tx_id"], block_number=tx.get("block_number"),
                                 status="VALID", payload=fields))
    db.flush()
    return True


def verify_delivery(artifact_id, version, expected_tx=None):
    with transaction() as u:
        db = u.session
        a = db.scalar(select(Artifact).filter_by(artifact_id=artifact_id, version=version))
        if not a:
            raise Error(404, "成果不存在")
        ex = db.get(Execution, a.execution_id)
        original = db.get(File, a.file_id)
        task_id, row_id = a.task_id, a.id
        fields = dict(artifact_id=artifact_id, version=version, sha256=original.sha256,
                      order_id=ex.order_id, subtask_id=ex.subtask_id, agent_id=ex.agent_id,
                      round=ex.round, kind=a.kind)
    path = f"/orders/{segment(fields['order_id'])}/evidence/{segment(artifact_id)}/{version}"
    result = remote.call(GATEWAY, path)
    same(result, fields)
    tx_id = result.get("tx_id") or expected_tx
    if expected_tx and tx_id != expected_tx:
        raise Error(409, "成果交易号不一致", 5002)
    tx = remote.verify_tx(tx_id)
    # 部分网关仅返回交易状态。若还返回业务字段，必须与该版本一致。
    expected = {"tx_type": "SubmitEvidence", "business_id": artifact_id, "version": version}
    same(tx, {k: v for k, v in expected.items() if k in tx or not result.get("tx_id")})
    with transaction() as u:
        db = u.session
        db.get(Task, task_id, with_for_update=True)
        a = db.get(Artifact, row_id)
        if a.tx_id and a.tx_id != tx_id:
            raise Error(409, "版本已有其他存证")
        if record(db, tx, "SubmitEvidence", artifact_id, fields):
            a.tx_id = tx_id
            u.executions.append_log(task_id, "EVIDENCE_COMMITTED", dict(fields, tx_id=tx_id), execution_id=a.execution_id)
    return dict(fields, tx_id=tx_id)


def verify_failure(event):
    with transaction() as u:
        db = u.session
        ex = db.get(Execution, event.execution_id)
        if not ex or not ex.parent_execution_id or db.get(Order, ex.order_id).task_id != event.task_id:
            raise Error(409, "无法定位子执行")
        fields = dict(order_id=ex.order_id, execution_id=ex.execution_id, subtask_id=ex.subtask_id,
                      round=ex.round, attempt=ex.attempt)
        tx_id = (ex.metrics or {}).get("failure_tx_id")
        if tx_id and tx_id == event.payload.get("failure_tx_id"):
            return
    path = (f"/orders/{segment(fields['order_id'])}/failures/{fields['round']}/"
            f"{segment(fields['subtask_id'])}/{fields['attempt']}")
    failure = remote.call(GATEWAY, path)
    same(failure, fields)
    tx_id = failure.get("tx_id")
    if not tx_id or tx_id != event.payload.get("failure_tx_id"):
        raise Error(409, "失败记录仍待核验", 5002)
    tx = remote.verify_tx(tx_id)
    expected = {"tx_type": "RecordFailure", "business_id": event.execution_id}
    same(tx, {k: v for k, v in expected.items() if k in tx})
    with transaction() as u:
        u.session.get(Task, event.task_id, with_for_update=True)
        record(u.session, tx, "RecordFailure", event.execution_id, fields)


def review_manifest(order_id, number):
    """按已购分工取最后成功交付，重做时复用未变项。调用方只决定开启时机。"""
    from backend.app.integrations.storage import KINDS
    with transaction() as u:
        db = u.session
        order = db.get(Order, order_id)
        if not order or number not in (1, 2) or order.status != ("ESCROWED" if number == 1 else "REVISING"):
            raise Error(409, "订单不在本轮执行期")
        root = db.scalar(select(Execution).filter_by(order_id=order_id, round=number, parent_execution_id=None))
        if not root or root.status != "COMPLETED":
            raise Error(409, "本轮执行尚未结束")
        manifest = []
        for item in u.orders.get(order_id)["items"]:
            producer = db.scalar(select(Execution).where(
                Execution.order_id == order_id, Execution.subtask_id == item["subtask_id"],
                Execution.agent_id == item["agent_id"], Execution.round <= number
            ).order_by(Execution.round.desc(), Execution.attempt.desc()).limit(1))
            if not producer or producer.status != "COMPLETED":
                raise Error(409, "子任务未交付")
            rows = db.execute(select(Artifact, File).join(File, File.file_id == Artifact.file_id)
                              .join(BlockchainTransaction, BlockchainTransaction.tx_id == Artifact.tx_id)
                              .where(Artifact.execution_id == producer.execution_id,
                                     BlockchainTransaction.tx_type == "SubmitEvidence",
                                     BlockchainTransaction.status == "VALID")).all()
            expected = KINDS.get(item["capability"])
            if not expected or len(rows) != len(expected) or {a.kind for a, _ in rows} != expected:
                raise Error(409, "存证缺失、重复或类型错误")
            manifest.extend(dict(artifact_id=a.artifact_id, version=a.version, sha256=f.sha256)
                            for a, f in rows)
        if not manifest or len({m["artifact_id"] for m in manifest}) != len(manifest):
            raise Error(409, "交付清单无效")
        return sorted(manifest, key=lambda m: (m["artifact_id"], m["version"]))


def start_review(order_id, review_id, number):
    """传入由 01 持久化的验收编号。响应未知时只查原编号，不重新开轮。"""
    from backend.app.models import Review
    segment(review_id)
    manifest = review_manifest(order_id, number)
    body = dict(review_id=review_id, round=number, manifest=manifest, artifact_manifest_hash=digest(manifest))
    scope = ("backend", "review.start", order_id + "-" + str(number))
    with transaction() as u:
        saved = u.requests.replay(*scope, digest(body))
        if not saved:
            root = u.session.scalar(select(Execution).filter_by(
                order_id=order_id, round=number, parent_execution_id=None))
            root_id = root.execution_id
            order = u.session.get(Order, order_id)
            task_id, plan_id = order.task_id, order.plan_id
    # 子执行回查可能先于编排端收尾。仅首次开轮需要等待，已提交的交易仍须回查。
    if not saved:
        result = remote.query_execution(root_id)
        if (result.get("status") != "COMPLETED" or result.get("order_id") != order_id
                or result.get("task_id") != task_id or result.get("plan_id") != plan_id
                or result.get("round") != number):
            raise Error(409, "等待编排端确认本轮交付", 3003)
        outputs = result.get("outputs")
        if not isinstance(outputs, list) or not all(isinstance(o, dict) for o in outputs):
            raise Error(409, "编排端成果清单缺失", 3003)
        actual = [{k: o.get(k) for k in ("artifact_id", "version", "sha256")} for o in outputs]
        if sorted(actual, key=lambda m: str(m["artifact_id"])) != manifest:
            raise Error(409, "编排端成果与存证不一致", 3003)
    with transaction() as u:
        saved = u.requests.claim(*scope, digest(body), review_id)
        if not saved:
            u.requests.finish(*scope, {"review_id": review_id}, status="PROCESSING")
    tx_id = None
    if not saved:
        ack = remote.call(GATEWAY, f"/orders/{segment(order_id)}/reviews", key=review_id, body=body)
        tx_id = remote.receipt_id(ack, review_id)
        if tx_id:
            with transaction() as u:
                u.requests.finish(*scope, {"review_id": review_id, "tx_id": tx_id}, status="PROCESSING")
    else:
        tx_id = saved.get("tx_id")
    ledger = remote.call(GATEWAY, "/reviews/" + review_id)
    same(ledger, dict(order_id=order_id, review_id=review_id, round=number,
                      artifact_manifest_hash=body["artifact_manifest_hash"]))
    if tx_id and ledger.get("start_tx_id") and tx_id != ledger["start_tx_id"]:
        raise Error(409, "验收交易号不一致", 5002)
    tx = remote.verify_tx(tx_id or ledger.get("start_tx_id"))
    with transaction() as u:
        db = u.session
        order = db.get(Order, order_id)
        task = db.get(Task, order.task_id, with_for_update=True)
        db.refresh(order, with_for_update=True)
        if db.get(Review, review_id):
            return review_id
        if order.status != ("ESCROWED" if number == 1 else "REVISING") or task.status != "RUNNING":
            raise Error(409, "订单已变更")
        record(db, tx, "StartReview", review_id, body)
        policy = ledger.get('review_policy', 'MULTI_V1')
        if policy not in ('BUYER_V1', 'MULTI_V1'):
            raise Error(409, '未知验收规则', 6001)
        db.add(Review(order_id=order_id, status="OPEN", review_policy=policy, **body))
        u.results.transition({"order_id": order_id, "task_id": task.task_id}, "REVIEWING", status="REVIEWING")
        u.requests.finish(*scope, {"review_id": review_id, "tx_id": tx["tx_id"]})
        u.executions.append_log(task.task_id, "REVIEW_STARTED", {"review_id": review_id, "tx_id": tx["tx_id"], "round": number})
    return review_id


def submit_vote(actor, review_id, key, *, number, manifest_hash, decision, rejected_artifact_ids=None, comment=None):
    """转交已登录用户的授权票。此方法返回受理回执，计票由链上查询决定。"""
    from backend.app.models import Review
    with transaction() as u:
        review = u.session.get(Review, review_id)
        if not review:
            raise Error(404, "验收轮次不存在")
        order = u.session.get(Order, review.order_id)
        buyer = actor.role == "CLIENT" and actor.user_id == order.user_id and review.status == "OPEN"
        supervisor = actor.role == "SUPERVISOR" and actor.org_id == "ORG-004" and review.status == "DISPUTED"
        if not (buyer or supervisor):
            raise Error(403, "当前身份无权投票", 6001)
        if (order.status != "REVIEWING" or type(number) is not int or review.round != number
                or review.artifact_manifest_hash != manifest_hash or decision not in ("APPROVE", "REJECT")):
            raise Error(409, "验收状态或清单已变更", 6001)
        body = dict(round=number, artifact_manifest_hash=manifest_hash, decision=decision)
        if comment is not None:
            body["comment"] = comment
        if rejected_artifact_ids:
            if (decision != "REJECT" or not isinstance(rejected_artifact_ids, list)
                    or any(not isinstance(a, str) for a in rejected_artifact_ids)
                    or not set(rejected_artifact_ids) <= {a["artifact_id"] for a in review.manifest}):
                raise Error(422, "反对票仅能引用本轮成果", 6001)
            body["rejected_artifact_ids"] = rejected_artifact_ids
    return remote.call(GATEWAY, "/reviews/" + segment(review_id) + "/votes", key=key,
                       user=actor.user_id, body=body)


def wallet_id_for(actor):
    """余额和流水共用同一身份映射，不接受请求指定账户。"""
    from backend.app.models import User
    with transaction() as u:
        user = u.session.get(User, actor.user_id)
        if not user or user.org_id != actor.org_id or user.role != actor.role:
            raise Error(403, "无积分账户", 4001)
        if actor.role == "CLIENT" and user.wallet_id:
            wallet_id = user.wallet_id
        elif actor.role == "PROVIDER" and user.org_id in ("ORG-002", "ORG-003"):
            wallet_id = user.org_id
        else:
            raise Error(403, "无积分账户", 4001)
    return wallet_id


def wallet(actor):
    """只允许查询当前身份关联账户。"""
    wallet_id = wallet_id_for(actor)
    result = remote.call(GATEWAY, "/wallets/" + segment(wallet_id), user=actor.user_id)
    same(result, {"wallet_id": wallet_id})
    amounts = {k: result.get(k) for k in ("available_balance", "frozen_balance")}
    if any(type(v) is not int or v < 0 for v in amounts.values()):
        raise Error(409, "积分账户返回值无效", 4001)
    return dict(wallet_id=wallet_id, **amounts)
