"""AI 服务适配。01 决定何时开始、重试、重做或开启验收。"""

from sqlalchemy import select

from backend.app.core.wiring import get_executions, get_plans, transaction
from backend.app.domain.common import Error, digest, new_id
from backend.app.integrations import remote, storage
from backend.app.integrations.access import issue
from backend.app.integrations.chain import same
from backend.app.integrations.remote import GATEWAY, segment
from backend.app.models import (
    Agent, Artifact, BlockchainTransaction, Execution, File, Order, Review,
    Task, TaskPlan,
)


def sync_agent(agent_id):
    with transaction() as u:
        agent = u.session.get(Agent, agent_id)
        if not agent:
            raise Error(404, "智能体不存在")
        if agent.status == "RETIRED":
            return {"agent_id": agent_id, "status": "RETIRED"}
        org_id = agent.org_id
    try:
        state = remote.agent_state(org_id, agent_id)
    except Error:
        with transaction() as u:
            agent = u.session.get(Agent, agent_id, with_for_update=True)
            if agent and agent.org_id == org_id and agent.status != "RETIRED":
                agent.status = "OFFLINE"
        raise
    with transaction() as u:
        agent = u.session.get(Agent, agent_id, with_for_update=True)
        if agent and agent.org_id == org_id and agent.status != "RETIRED":
            agent.status = state["status"]
    return state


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
            u.executions.append_log(task_id, "TASK_PLANNING", {"plan_id": plan_id})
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
                get_plans().fail(task_id, plan_id, reason=exc.message)
            raise
    # 调度器异常时返回空草稿，有子任务的草稿仍需保存拒单明细。
    if data.get("status") in ("FAILED", "REJECTED") or (
        data.get("status") == "DRAFT" and data.get("subtasks") == []
    ):
        same(data, fields)
        get_plans().fail(task_id, plan_id, reason=data.get('reason') or '未生成可执行方案，请检查需求与所需材料')
        return
    if not data.get("subtasks"):
        if data.get("status") in ("QUOTED", "COMPLETED"):
            same(data, fields)
            get_plans().fail(task_id, plan_id)
        return
    parts = remote.plan_result(data, task_id, plan_id, revision)
    from backend.app.services.quotes import proposals
    try:
        parts = proposals(parts)
    except Error:
        get_plans().fail(task_id, plan_id)
        raise
    if all(p['accepted'] for p in parts):
        # 当前已接入能力全部使用销售表。附件允许通用存储，但收费报价前必须核验实际原件。
        try:
            inputs = req['input_files']
            if len(inputs) != 1 or not inputs[0]['filename'].lower().endswith(('.csv', '.xlsx')):
                raise Error(422, '所选服务需要一份 CSV 或 XLSX 销售数据表，请补充或调整附件后重新规划')
            with transaction() as u:
                source = u.session.get(File, inputs[0]['file_id'])
                if not source or source.task_id != task_id:
                    raise Error(409, '任务附件关联失效，请重新核对', 7005)
                same(inputs[0], {'file_id': source.file_id, 'filename': source.filename, 'sha256': source.sha256})
                filename, key, sha = source.filename, source.storage_key, source.sha256
            storage.inspect_bytes(filename, storage.read(key, sha), 'input')
        except Error as exc:
            get_plans().fail(task_id, plan_id, reason=exc.message)
            return
    for aid in {p.get("agent_id") for p in parts if p.get("accepted") and p.get("agent_id")}:
        sync_agent(aid)
    try:
        saved = get_plans().save(task_id, plan_id, revision, parts, total_amount=data.get("total_amount"),
                                 plan_hash=data.get("plan_hash"))
    except Error as exc:
        if exc.status == 422 or exc.code == 3002:
            get_plans().fail(task_id, plan_id)
        raise
    with transaction() as u:
        u.session.get(Task, task_id, with_for_update=True)
        scope = ("backend", "plan.notify", plan_id)
        if not u.requests.claim(*scope, digest(fields), plan_id):
            u.executions.append_log(task_id, "PLAN_CREATED", {"plan_id": plan_id, "status": saved["status"],
                                                      "total_amount": saved["total_amount"]})
            u.requests.finish(*scope, {"plan_id": plan_id})
    return saved


def start_execution(order_id, *, review_id=None, subtask_ids=None, reason=None):
    """登记成功后派发。已登记请求先回查，仅明确 404 时按原编号补发。"""
    service = get_executions()
    registration = service.register_execution(
        order_id, review_id=review_id, subtask_ids=subtask_ids, reason=reason
    )
    eid = registration["execution_id"]
    if not registration["dispatch"]:
        if registration["status"] == "PENDING":
            from backend.app.integrations.recovery import recover_execution
            recover_execution(eid)
        return {"execution_id": eid, "status": registration["status"]}
    return dispatch_execution(eid)


def dispatch_execution(eid):
    """使用已持久化的原请求。调用方须是首次派发或已确认远端不存在。"""
    from backend.app.services.results import escrow_snapshot
    with transaction() as u:
        ex = u.session.get(Execution, eid)
        if not ex or ex.parent_execution_id or ex.status != "PENDING":
            raise Error(409, "根执行不在待派发状态")
        state = u.results.lock(ex.order_id)
        order = state["order"]
        if (order["status"] != ("ESCROWED" if ex.round == 1 else "REVISING")
                or state["tx"]["status"] != "VALID" or not order["escrow_tx_id"]
                or state["tx"]["tx_id"] != order["escrow_tx_id"]):
            raise Error(409, "订单当前不可执行")
        request = (ex.metrics or {}).get("dispatch_request")
        if not request and ex.round == 1:
            # 兼容修复前登记的首轮执行，从锁定方案恢复原业务参数。
            locked = escrow_snapshot(state)
            plan = u.session.get(TaskPlan, order["plan_id"])
            fields = ("task_id", "plan_id", "task_revision", "plan_hash", "total_amount")
            body = {k: locked[k] for k in ("task_id", "order_id", "plan_id")}
            body.update(execution_id=eid, round=1, escrow_tx_id=order["escrow_tx_id"],
                        input_files=plan.plan_content["input_files"],
                        plan={**{k: v for k, v in plan.plan_content.items() if k != "acceptance"}, **{k: locked[k] for k in fields}})
            request = dict(path="/executions", body=body)
            ex.metrics = {**(ex.metrics or {}), "dispatch_request": request}
        if not request:
            raise Error(409, "缺少原始派发请求，需核对原重做参数")
    ack = remote.call("ORCHESTRATOR", request["path"], body=request["body"], key=eid)
    same(ack, {"execution_id": eid})
    if ack.get("status") not in ("PENDING", "RUNNING", "COMPLETED"):
        raise Error(409, "执行受理状态待核验")
    get_executions().acknowledge_execution(eid)
    return ack


def acknowledge(eid):
    return get_executions().acknowledge_execution(eid)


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
        if not review or review.status not in ('OPEN', 'DISPUTED'):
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
    if ledger.get('review_policy') == 'BUYER_V1':
        remote.verify_tx(ledger.get('start_tx_id'))
        try:
            job = remote.call('AI_REVIEWER', path)
        except Error as exc:
            if exc.status == 404:
                raise Error(409, '尚未获取 AI 参考意见（可选），不影响买家验收') from None
            raise
        report = job.get('ai_report')
        if job.get('status') != 'COMPLETED' or not job.get('reference_only') or not isinstance(report, dict):
            raise Error(409, 'AI 参考意见：' + (job.get('pending_reason') or '尚未生成；可选获取，不影响买家验收'))
        same(report, {k: ledger[k] for k in ('review_id', 'order_id', 'round', 'artifact_manifest_hash')})
        if digest(report) != job.get('report_hash'):
            raise Error(409, 'AI 参考意见摘要不一致', 6001)
        return dict(report, reference_only=True)
    votes = [v for v in ledger.get("votes", []) if v.get("role") == "AI_REVIEWER"]
    if len(votes) != 1:
        pending = remote.call('AI_REVIEWER', path)
        reason = pending.get('pending_reason')
        raise Error(409, 'AI 评审待处理：' + reason if reason else 'AI 评审处理中，投票尚未确认')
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
            u.executions.append_log(task.task_id, "AI_REVIEW_COMPLETED", dict(review_id=review_id, file_id=fid,
                                                              tx_id=vote["tx_id"]))
    return dict(report, vote_tx_id=vote["tx_id"])
