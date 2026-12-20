"""AI 服务适配。01 决定何时开始、重试、重做或开启验收。"""
from datetime import UTC, datetime

from sqlalchemy import select

from backend.app.core.wiring import get_plans, transaction
from backend.app.domain.common import Error, digest, new_id
from backend.app.integrations import remote, storage
from backend.app.integrations.access import issue
from backend.app.integrations.chain import same
from backend.app.integrations.remote import GATEWAY, segment
from backend.app.models import (
    Agent, Artifact, BlockchainTransaction, Execution, File, Order, Review,
    Subtask, Task, TaskPlan,
)
from backend.app.services.progress import emit


def sync_agent(agent_id):
    with transaction() as u:
        agent = u.session.get(Agent, agent_id)
        if not agent:
            raise Error(404, "智能体不存在")
        org_id = agent.org_id
    state = remote.agent_state(org_id, agent_id)
    with transaction() as u:
        agent = u.session.get(Agent, agent_id, with_for_update=True)
        if agent and agent.org_id == org_id:
            agent.status = state["status"]
    return state


def _plan_failure(task_id, plan_id):
    with transaction() as u:
        task = u.session.get(Task, task_id, with_for_update=True)
        plan = u.session.get(TaskPlan, plan_id)
        if (task.status == "PLANNING" and plan.status == "DRAFT"
                and plan.task_revision == task.revision and plan.task_id == task_id):
            plan.status, task.status = "SUPERSEDED", "DRAFT"
            emit(u.session, task_id, "TASK_PLANNING", {"plan_id": plan_id, "status": "FAILED"})


def sync_plan(plan_id):
    with transaction() as u:
        db = u.session
        plan = db.get(TaskPlan, plan_id)
        if not plan or plan.status != "DRAFT":
            return
        task_id, revision = plan.task_id, plan.task_revision
        task = db.get(Task, task_id, with_for_update=True)
        if task.status != "PLANNING" or u.plans.latest(task_id)["plan_id"] != plan_id:
            return
        fields = dict(task_id=task_id, plan_id=plan_id, task_revision=revision)
        req = {k: plan.plan_content[k] for k in ("description", "requirements", "input_files")}
        # 同一方案只受理一次。中断后优先 GET，明确不存在时沿用原幂等键。
        scope = ("backend", "plan.dispatch", plan_id)
        previous = u.requests.claim(*scope, digest(fields), plan_id)
        if not previous:
            emit(db, task_id, "TASK_PLANNING", {"plan_id": plan_id})
            u.requests.finish(*scope, {"plan_id": plan_id})
    try:
        data = remote.call("ORCHESTRATOR", "/plans/" + segment(plan_id)) if previous else None
    except Error as exc:
        if exc.status != 404:
            raise
        data = None
    if data is None:
        try:
            data = remote.call("ORCHESTRATOR", "/plans",
                               body=dict(**fields, **req, file_token=issue("plan", plan_id)), key=plan_id)
        except Error as exc:
            if exc.status == 422:
                _plan_failure(task_id, plan_id)
            raise
    if data.get("status") in ("FAILED", "REJECTED"):
        same(data, fields)
        _plan_failure(task_id, plan_id)
        return
    if not data.get("subtasks"):
        if data.get("status") in ("QUOTED", "COMPLETED"):
            same(data, fields)
            _plan_failure(task_id, plan_id)
        return
    parts = remote.plan_result(data, task_id, plan_id, revision)
    from backend.app.services.quotes import proposals
    try:
        parts = proposals(parts)
    except Error:
        _plan_failure(task_id, plan_id)
        raise
    for aid in {p.get("agent_id") for p in parts if p.get("accepted") and p.get("agent_id")}:
        sync_agent(aid)
    try:
        saved = get_plans().save(task_id, plan_id, revision, parts, total_amount=data.get("total_amount"),
                                 plan_hash=data.get("plan_hash"))
    except Error as exc:
        if exc.status == 422 or exc.code == 3002:
            _plan_failure(task_id, plan_id)
        raise
    with transaction() as u:
        u.session.get(Task, task_id, with_for_update=True)
        scope = ("backend", "plan.notify", plan_id)
        if not u.requests.claim(*scope, digest(fields), plan_id):
            emit(u.session, task_id, "PLAN_CREATED", {"plan_id": plan_id, "status": saved["status"],
                                                      "total_amount": saved["total_amount"]})
            u.requests.finish(*scope, {"plan_id": plan_id})
    return saved


def start_execution(order_id, *, review_id=None, subtask_ids=None, reason=None):
    """由 01 调用。只在托管已确认后登记根执行，先落库再联系调度器。"""
    with transaction() as u:
        db = u.session
        local = u.orders.get(order_id)
        if not local:
            raise Error(404, "订单不存在")
        task = db.get(Task, local["task_id"], with_for_update=True)
        order = db.get(Order, order_id, with_for_update=True)
        phase, number = ("REVISING", 2) if review_id else ("ESCROWED", 1)
        if (order.status != phase or task.status not in (phase, "RUNNING")
                or not order.escrow_tx_id or local["validation_status"] != "VALID"):
            raise Error(409, "订单尚未获准执行")
        root = db.scalar(select(Execution).filter_by(order_id=order_id, round=number,
                                                     parent_execution_id=None))
        if root:
            return {"execution_id": root.execution_id, "status": root.status}
        eid = new_id("EXE")
        metrics = {}
        if review_id:
            review = db.get(Review, review_id)
            prior = db.scalar(select(Execution).filter_by(order_id=order_id, round=1, parent_execution_id=None))
            if (not prior or not review or review.order_id != order_id or review.round != 1
                    or review.status != "REJECTED" or not subtask_ids
                    or not set(subtask_ids) <= {i["subtask_id"] for i in local["items"]}):
                raise Error(409, "重做请求无效")
            rebuild = set(subtask_ids)
            while True:
                expanded = rebuild | {i["subtask_id"] for i in local["items"]
                                      if rebuild.intersection(i["dependencies"])}
                if expanded == rebuild:
                    break
                rebuild = expanded
            metrics["rebuild"] = sorted(rebuild)
            for sid in sorted(rebuild):
                db.get(Subtask, sid).status = "PENDING"
            path = "/executions/" + segment(prior.execution_id) + "/revise"
            body = dict(execution_id=eid, review_id=review_id, subtask_ids=subtask_ids, reason=reason, round=2)
        else:
            path = "/executions"
            body = {k: local[k] for k in ("task_id", "order_id", "plan_id", "escrow_tx_id")}
            saved_plan = db.get(TaskPlan, order.plan_id)
            locked = dict(saved_plan.plan_content, task_id=task.task_id, plan_id=order.plan_id,
                          task_revision=saved_plan.task_revision, plan_hash=saved_plan.plan_hash,
                          total_amount=saved_plan.total_amount)
            body.update(execution_id=eid, round=1, plan=locked,
                        input_files=u.tasks.get(task.task_id)["input_files"])
        db.add(Execution(execution_id=eid, order_id=order_id, status="PENDING", round=number,
                         attempt=1, metrics=metrics))
    ack = remote.call("ORCHESTRATOR", path, body=body, key=eid)
    same(ack, {"execution_id": eid})
    acknowledge(eid)
    return ack


def acknowledge(eid):
    """只在调度器受理或已查到执行后推进。超时留下 PENDING 供查询。"""
    with transaction() as u:
        db = u.session
        root = db.get(Execution, eid)
        order = db.get(Order, root.order_id)
        task = db.get(Task, order.task_id, with_for_update=True)
        db.refresh(root)
        db.refresh(order)
        if root.status != "PENDING" or root.parent_execution_id:
            return
        phase = "ESCROWED" if root.round == 1 else "REVISING"
        if order.status != phase or task.status != phase:
            raise Error(409, "执行受理时订单状态已变化")
        root.status = task.status = "RUNNING"
        root.started_at = datetime.now(UTC)


def retry(execution_id, reason):
    with transaction() as u:
        db = u.session
        ex = db.get(Execution, execution_id)
        if (not ex or ex.status != "FAILED" or not ex.parent_execution_id or ex.attempt != 1
                or not (ex.metrics or {}).get("failure_tx_id")
                or db.get(Order, ex.order_id).status != ("ESCROWED" if ex.round == 1 else "REVISING")):
            raise Error(409, "当前执行不可重试")
        path = "/executions/" + segment(ex.parent_execution_id) + "/retry"
        body = dict(round=ex.round, subtask_id=ex.subtask_id, reason=reason)
    return remote.call("ORCHESTRATOR", path, body=body, key="retry-" + execution_id)


def request_review(review_id):
    with transaction() as u:
        db = u.session
        review = db.get(Review, review_id)
        if not review or review.status != "OPEN":
            raise Error(409, "验收尚未开启")
        order = u.orders.get(review.order_id)
        if order["status"] != "REVIEWING":
            raise Error(409, "订单未进入验收")
        plan = db.get(TaskPlan, order["plan_id"]).plan_content
        body = {k: plan[k] for k in ("description", "requirements", "input_files")}
        files = {}
        for item in review.manifest:
            art = db.scalar(select(Artifact).filter_by(artifact_id=item["artifact_id"],
                                                       version=item["version"], task_id=order["task_id"]))
            if (not art or db.get(File, art.file_id).sha256 != item["sha256"] or not art.tx_id
                    or not db.scalar(select(BlockchainTransaction).filter_by(
                        tx_id=art.tx_id, status="VALID", tx_type="SubmitEvidence"))):
                raise Error(409, "存证尚未核验")
            files[art.artifact_id] = art.file_id
        if not files or digest(review.manifest) != review.artifact_manifest_hash:
            raise Error(409, "清单摘要不符")
        body.update(review_id=review_id, order_id=review.order_id, task_id=order["task_id"],
                    round=review.round, requirements_hash=order["requirements_hash"],
                    manifest=review.manifest, artifact_manifest_hash=review.artifact_manifest_hash,
                    file_ids=files, file_token=issue("review", review_id))
    ledger = remote.call(GATEWAY, "/reviews/" + segment(review_id))
    same(ledger, {k: body[k] for k in ("review_id", "order_id", "round", "artifact_manifest_hash")})
    return remote.call("AI_REVIEWER", "/reviews", body=body, key=review_id)


def archive_report(review_id):
    import json
    path = "/reviews/" + segment(review_id)
    ledger = remote.call(GATEWAY, path)
    votes = [v for v in ledger.get("votes", []) if v.get("role") == "AI_REVIEWER"]
    if len(votes) != 1:
        raise Error(409, "AI 票尚未确认")
    vote = votes[0]
    remote.verify_tx(vote.get("tx_id"))
    report = remote.call("AI_REVIEWER", path)
    if "ai_report" in report:
        report = report["ai_report"]
    if not isinstance(report, dict) or "vote_tx_id" in report or digest(report) != vote.get("report_hash"):
        raise Error(409, "AI 报告与链上摘要不一致", 6001)
    raw = json.dumps(report, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    with transaction() as u:
        db = u.session
        order = db.get(Order, ledger.get("order_id"))
        if not order:
            raise Error(404, "订单不存在")
        task = db.get(Task, order.task_id, with_for_update=True)
        review = db.get(Review, review_id, with_for_update=True)
        if not review:
            raise Error(404, "验收不存在")
        same(ledger, dict(review_id=review_id, order_id=review.order_id, round=review.round,
                          artifact_manifest_hash=review.artifact_manifest_hash))
        if not review.ai_report_file_id:
            fid = new_id("FIL")
            db.add(File(file_id=fid, owner_id=task.user_id, task_id=task.task_id, filename="ai-report.json",
                        sha256=vote["report_hash"], storage_key=storage.store(raw), size_bytes=len(raw),
                        mime_type="application/json"))
            db.flush()
            review.ai_report_file_id = fid
            emit(db, task.task_id, "AI_REVIEW_COMPLETED", dict(review_id=review_id, file_id=fid,
                                                              tx_id=vote["tx_id"]))
    return dict(report, vote_tx_id=vote["tx_id"])
