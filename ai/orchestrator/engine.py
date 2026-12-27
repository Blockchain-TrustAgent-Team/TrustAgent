"""可恢复的依赖调度。未知结果保留待核验，失败与退款仅信任网关查询。"""
import asyncio
from datetime import datetime, timezone

from pydantic import ValidationError

from ai.orchestrator.clients import segment
from ai.orchestrator.models import Artifact
from ai.orchestrator.protocol import KINDS, Error, descendants, new_id, snapshot


def needs_recovery(root):
    return root["status"] in ("PENDING", "RUNNING") or any(
        child["status"] in ("PENDING", "RUNNING") for child in root.get("children", []))


class Engine:
    def __init__(self, store, services):
        self.store, self.services = store, services
        self.locks = {}

    async def event(self, root, event_type, child=None, payload=None):
        # 每个逻辑事件持久化一次，重发使用相同 event_id。
        child = child or root
        identity = child["execution_id"] + ":" + event_type
        try:
            event = self.store.get("event", identity)
        except Error:
            event = {"event_id": new_id("EVT"), "task_id": root["task_id"],
                     "execution_id": child["execution_id"], "event_type": event_type,
                     "occurred_at": datetime.now(timezone.utc).isoformat(),
                     "payload": payload or {}, "delivered": False}
            self.store.put("event", identity, event)
        if not event["delivered"] or event_type == "AGENT_STARTED":
            body = {k: v for k, v in event.items() if k != "delivered"}
            receipt = await self.services.call("backend", "POST", "/internal/execution-events", body, key=event["event_id"])
            event["delivered"] = True
            self.store.put("event", identity, event)
            return receipt
        return {}

    async def verify_order(self, request, *, terminal=False, order=None):
        plan = request["plan"]
        computed = snapshot(plan)
        if computed["plan_hash"] != plan["plan_hash"] or computed["total_amount"] != plan["total_amount"]:
            raise Error(422, "锁定方案摘要或金额不一致")
        if not await self.services.valid_tx(request["escrow_tx_id"]):
            raise Error(409, "托管尚未确认为 VALID，请回查")
        order = order if order is not None else await self.services.order(request["order_id"])
        for key in ("order_id", "task_id", "plan_id", "escrow_tx_id"):
            if order.get(key) != request[key]:
                raise Error(409, "链上订单与执行请求不匹配")
        for key in ("task_revision", "plan_hash", "requirements_hash", "input_hashes", "total_amount", "items"):
            if order.get(key) != computed[key]:
                raise Error(409, "锁定快照与链上订单不一致：" + key)
        if terminal:
            return order
        expected_status = "ESCROWED" if request["round"] == 1 else "REVISING"
        if order.get("status") != expected_status:
            raise Error(409, "订单当前不可执行")
        if order.get("escrow_amount") != computed["total_amount"]:
            raise Error(409, "托管金额不匹配")
        return order

    def create(self, body, key):
        request = body.model_dump() if hasattr(body, "model_dump") else body
        root = {**request, "status": "PENDING", "children": [], "outputs": [], "waiting_reason": None}
        # 跨幂等键也限制同一订单同轮只有一个根执行。
        existing = [r for r in self.store.all("execution") if r["order_id"] == request["order_id"] and r["round"] == request["round"]]
        if existing and existing[0]["execution_id"] != request["execution_id"]:
            raise Error(409, "订单本轮已有根执行")
        return self.store.claim("execute", key, request, "execution", request["execution_id"], root)

    async def confirmed_failure(self, root, child):
        record = await self.services.call("gateway", "GET",
            f"/orders/{segment(root['order_id'])}/failures/{root['round']}/{segment(child['subtask_id'])}/{child['attempt']}")
        fields = ("order_id", "round", "subtask_id", "attempt", "execution_id")
        expected = {**child, "order_id": root["order_id"], "round": root["round"]}
        if any(record.get(k) != expected[k] for k in fields):
            return False
        tx_id = child.get("failure_tx_id")
        return bool(tx_id and record.get("tx_id") == tx_id and await self.services.valid_tx(tx_id))

    async def finish_order(self, root, order):
        """终态只读收尾：不重新派发、不补造执行结果，也不重复上报事件。"""
        await self.verify_order(root, terminal=True, order=order)
        refunded = order["status"] == "REFUNDED"
        reason = order.get("refund_reason")
        if refunded and reason not in ("EXECUTION_FAILED", "REVIEW_REJECTED"):
            raise Error(409, "订单退款原因待核验")
        tx = order.get("refund_tx_id" if refunded else "settlement_tx_id")
        if order.get("escrow_amount") != 0 or not tx or not await self.services.valid_tx(tx):
            raise Error(409, "订单终态交易尚未确认 VALID")
        parts, pending = await self.collect_results(root)
        root["status"] = "FAILED" if refunded and reason == "EXECUTION_FAILED" else "COMPLETED"
        latest = {c["subtask_id"]: c for c in root["children"]}
        if all(sid in latest and latest[sid]["status"] == "COMPLETED" for sid in parts):
            root["outputs"] = [o for sid in parts for o in latest[sid]["outputs"]]
        root["waiting_reason"] = "订单已结束，子执行结果待核验：" + pending[0] if pending else None

    async def collect_results(self, root):
        """只回查已登记的子执行，不派发任务或重发事件。"""
        parts = {p["subtask_id"]: p for p in root["plan"]["subtasks"]}
        pending = []
        for child in root["children"]:
            if child["status"] not in ("PENDING", "RUNNING"):
                continue
            part = parts[child["subtask_id"]]
            service = "org2" if part["org_id"] == "ORG-002" else "org3"
            try:
                result = await self.services.call(service, "GET", "/executions/" + segment(child["execution_id"]))
                for field in ("execution_id", "parent_execution_id", "task_id", "order_id", "plan_id",
                              "subtask_id", "agent_id", "round", "attempt"):
                    expected = child[field] if field in child else root[field]
                    if type(result.get(field)) is not type(expected) or result.get(field) != expected:
                        raise Error(409, "终态子执行查询与原请求不匹配")
                await self.apply_result(root, part, child, result, notify=False)
                if child["status"] in ("PENDING", "RUNNING"):
                    pending.append("子执行结果尚未结束")
            except Error as exc:
                # 包括 404：订单已结束，不能再补发，只保留待核验原因。
                pending.append(exc.message)
        return parts, pending

    async def recover_delivery(self, root, order, review):
        """后端可能先完成存证回查并开轮。只在首轮链上清单完全匹配时收尾。"""
        await self.verify_order(root, terminal=True, order=order)
        if (order.get("current_round") != 2 or order.get("escrow_amount") != root["plan"]["total_amount"]
                or not review.get("start_tx_id") or not await self.services.valid_tx(review["start_tx_id"])):
            raise Error(409, "首轮验收交易待核验")
        parts, pending = await self.collect_results(root)
        latest = {c["subtask_id"]: c for c in root["children"]}
        if pending or any(sid not in latest or latest[sid]["status"] != "COMPLETED" for sid in parts):
            raise Error(409, "首轮子执行结果待核验")
        outputs = [o for sid in parts for o in latest[sid]["outputs"]]
        manifest = [dict(artifact_id=o["artifact_id"], version=o["version"], sha256=o["sha256"]) for o in outputs]
        if (not manifest or sorted(manifest, key=lambda m: m["artifact_id"]) !=
                sorted(review.get("manifest", []), key=lambda m: m["artifact_id"])):
            raise Error(409, "首轮成果与链上验收清单不一致")
        root.update(status="COMPLETED", outputs=outputs, waiting_reason=None)
        self.store.put("execution", root["execution_id"], root)

    async def run(self, identity):
        lock = self.locks.setdefault(identity, asyncio.Lock())
        async with lock:
            root = self.store.get("execution", identity)
            if not needs_recovery(root):
                return root
            try:
                current = await self.services.order(root["order_id"])
                if current.get("status") in ("SETTLED", "REFUNDED"):
                    await self.finish_order(root, current)
                    self.store.put("execution", identity, root)
                    return root
                if root["status"] in ("COMPLETED", "FAILED"):
                    return root
                await self.verify_order(root)
                await self.event(root, "EXECUTION_STARTED", payload={"order_id": root["order_id"], "round": root["round"]})
                root.update(status="RUNNING", waiting_reason=None)
                parts = root["plan"]["subtasks"]
                # 每轮最多五层，网络未决留待后台下次回查。
                for _ in range(6):
                    latest = {c["subtask_id"]: c for c in root["children"]}
                    completed = {sid for sid, c in latest.items() if c["status"] == "COMPLETED"}
                    if len(completed) == len(parts):
                        root["status"] = "COMPLETED"
                        root["outputs"] = [o for p in parts for o in latest[p["subtask_id"]]["outputs"]]
                        break
                    ready = [p for p in parts if p["subtask_id"] not in completed and set(p["dependencies"]) <= completed]
                    if not ready:
                        raise Error(409, "依赖未完成，等待核验")
                    # 创建记录串行，真实执行按就绪层并行。
                    for part in ready:
                        child = latest.get(part["subtask_id"])
                        if child and child["status"] == "FAILED":
                            if not await self.confirmed_failure(root, child):
                                raise Error(409, "失败记录尚未确认 VALID")
                            if child["attempt"] == 2:
                                root.update(status="FAILED", waiting_reason="第二次失败已确认；退款由合约处理，请查询订单")
                                self.store.put("execution", identity, root)
                                return root
                            child = None
                        if child is None:
                            attempts = [c["attempt"] for c in root["children"] if c["subtask_id"] == part["subtask_id"]]
                            child = self.new_child(root, part, max(attempts, default=0) + 1, latest)
                            root["children"].append(child)
                        latest[part["subtask_id"]] = child
                    self.store.put("execution", identity, root)
                    results = await asyncio.gather(*(self.step(root, part, latest[part["subtask_id"]]) for part in ready), return_exceptions=True)
                    self.store.put("execution", identity, root)
                    failures = [r for r in results if isinstance(r, Exception)]
                    if failures:
                        first = failures[0]
                        raise first if isinstance(first, Error) else Error(503, "执行响应不符合协议，保留待核验")
                    if any(latest[p["subtask_id"]]["status"] not in ("COMPLETED", "FAILED") for p in ready):
                        raise Error(409, "子任务执行中或响应未知，等待查询")
            except Error as exc:
                root["waiting_reason"] = exc.message
            self.store.put("execution", identity, root)
            return root

    def new_child(self, root, part, attempt, latest):
        outputs = [o for dep in part["dependencies"] for o in latest[dep]["outputs"]]
        if part["capability"] == "report":
            outputs += [o for p in root["plan"]["subtasks"] if p["capability"] == "data_cleaning"
                        for o in latest.get(p["subtask_id"], {}).get("outputs", []) if o["kind"] == "change_log"]
        accepted = {"data_analysis": {"cleaned_table"}, "visualization": {"analysis"}, "insight": {"analysis"},
                    "report": {"analysis", "chart", "insight", "change_log"}}.get(part["capability"], set())
        files = [o["file_id"] for o in outputs if o["kind"] in accepted] if part["dependencies"] else [f["file_id"] for f in root["input_files"]]
        if not files:
            raise Error(422, "缺少前置输入文件")
        if part["capability"] in ("visualization", "insight", "report") and not any(o["kind"] == "analysis" for o in outputs):
            raise Error(422, "缺少统计分析输入")
        old_outputs = root.get("replaced_outputs", {}).get(part["subtask_id"], [])
        return dict(execution_id=new_id("EXE"), parent_execution_id=root["execution_id"], subtask_id=part["subtask_id"],
                    agent_id=part["agent_id"], round=root["round"], attempt=attempt, status="PENDING",
                    input_files=list(dict.fromkeys(files)), outputs=[], dispatched=False, replaces=old_outputs)

    async def step(self, root, part, child):
        service = "org2" if part["org_id"] == "ORG-002" else "org3"
        if part["org_id"] not in ("ORG-002", "ORG-003"):
            raise Error(422, "未知执行组织")
        receipt = await self.event(root, "AGENT_STARTED", child, {k: child[k] for k in
                         ("parent_execution_id", "subtask_id", "agent_id", "round", "attempt", "input_files")})
        if "input_files" in receipt and receipt["input_files"] != child["input_files"]:
            raise Error(403, "后端授权文件与派发输入不一致")
        body = {k: root[k] for k in ("task_id", "plan_id", "order_id")}
        body.update({k: child[k] for k in ("subtask_id", "execution_id", "parent_execution_id", "input_files", "round", "attempt")})
        body["requirements"] = root["plan"]["requirements"]
        if receipt.get("file_token"):
            body["file_token"] = receipt["file_token"]
        result = None
        if child["dispatched"]:
            try:
                result = await self.services.call(service, "GET", "/executions/" + segment(child["execution_id"]))
            except Error as exc:
                if exc.status != 404:
                    raise
                # 明确未受理才用原编号补发。超时和未知结果继续回查。
        if result is None:
            child["dispatched"] = True
            self.store.put("execution", root["execution_id"], root)
            await self.services.call(service, "POST", f"/agents/{segment(part['agent_id'])}/execute", body, key=child["execution_id"])
            result = await self.services.call(service, "GET", "/executions/" + segment(child["execution_id"]))
        elif result.get("status") in ("PENDING", "RUNNING") and receipt.get("file_token"):
            if result.get("execution_id") != child["execution_id"]:
                raise Error(503, "子执行返回编号不匹配")
            # 已受理但未完成：原业务参数和幂等键重入，只刷新短期文件授权。
            # 执行服务排除令牌后校验指纹，沿用原作业和上传/存证检查点。
            await self.services.call(service, "POST", f"/agents/{segment(part['agent_id'])}/execute", body, key=child["execution_id"])
            result = await self.services.call(service, "GET", "/executions/" + segment(child["execution_id"]))
        await self.apply_result(root, part, child, result)

    async def apply_result(self, root, part, child, result, *, notify=True):
        if result.get("execution_id") != child["execution_id"]:
            raise Error(503, "子执行返回编号不匹配")
        status = result.get("status")
        if status == "COMPLETED":
            try:
                outputs = [Artifact.model_validate(o).model_dump(exclude_none=True) for o in result.get("outputs", [])]
            except ValidationError:
                raise Error(503, "成果字段不合规") from None
            required = KINDS[part["capability"]]
            if {o["kind"] for o in outputs} != required or len(outputs) != len(required):
                raise Error(503, "必交成果缺失、重复或含未购类型")
            if len({o["file_id"] for o in outputs}) != len(outputs) or len({o["artifact_id"] for o in outputs}) != len(outputs):
                raise Error(503, "成果文件或编号重复")
            previous = {o["kind"]: o for o in child["replaces"]}
            if any(o["kind"] in previous and (o["artifact_id"] != previous[o["kind"]]["artifact_id"]
                    or o["version"] <= previous[o["kind"]]["version"]) for o in outputs):
                raise Error(503, "重做成果必须沿用 artifact_id 并增加版本")
            child.update(outputs=outputs, metrics=result.get("metrics", {}))
            if notify:
                await self.event(root, "AGENT_COMPLETED", child, {"subtask_id": part["subtask_id"], "outputs": outputs, "metrics": child["metrics"]})
            child["status"] = "COMPLETED"
        elif status == "FAILED":
            child["failure_tx_id"] = result.get("failure_tx_id")
            if not await self.confirmed_failure(root, child):
                raise Error(409, "执行方报失败，等待有效失败交易")
            if notify:
                await self.event(root, "AGENT_FAILED", child, {"subtask_id": part["subtask_id"], "round": root["round"],
                                 "attempt": child["attempt"], "failure_tx_id": child["failure_tx_id"]})
            child["status"] = "FAILED"
        elif status in ("PENDING", "RUNNING"):
            child["status"] = status
        else:
            raise Error(503, "未知执行状态，等待核验")

    async def retry(self, identity, request):
        root = self.store.get("execution", identity)
        if root["round"] != request.round or root["status"] in ("COMPLETED", "FAILED"):
            raise Error(409, "当前轮次不可重试")
        children = [c for c in root["children"] if c["subtask_id"] == request.subtask_id]
        if not children or children[-1]["status"] != "FAILED" or children[-1]["attempt"] != 1:
            raise Error(409, "仅允许首次确认失败项重试一次")
        await self.verify_order(root)
        if not await self.confirmed_failure(root, children[-1]):
            raise Error(409, "失败尚未确认")
        return root

    async def revise(self, identity, request, key):
        async with self.locks.setdefault(identity, asyncio.Lock()):
            return await self._revise(identity, request, key)

    async def _revise(self, identity, request, key):
        replay = self.store.replay("revise:" + identity, key, request.model_dump(), "execution")
        if replay:
            return replay
        root = self.store.get("execution", identity)
        if root["round"] != 1 or root["status"] not in ("COMPLETED", "RUNNING"):
            raise Error(409, "仅首轮已交付订单允许免费重做")
        review = await self.services.call("gateway", "GET", "/reviews/" + segment(request.review_id))
        order = await self.services.order(root["order_id"])
        if (order.get("status") != "REVISING" or review.get("review_id") != request.review_id
                or review.get("order_id") != root["order_id"] or review.get("round") != 1
                or review.get("status") != "REJECTED"):
            raise Error(409, "首轮尚未被链上验收拒绝")
        if root["status"] == "RUNNING":
            await self.recover_delivery(root, order, review)
        # 不信任调用方缩小重做范围，按有效票据合并标记。
        votes = review.get("votes", [])
        rejected = {a for vote in votes for a in vote.get("rejected_artifact_ids", [])}
        latest = {c["subtask_id"]: c for c in root["children"]}
        selected = {sid for sid, c in latest.items() if any(o["artifact_id"] in rejected for o in c["outputs"])}
        if rejected and not selected:
            raise Error(409, "验收标记未匹配已交付成果")
        if not rejected:
            selected = set(latest)
        affected = descendants(root["plan"]["subtasks"], selected)
        requested = set(request.subtask_ids or [request.subtask_id])
        if not requested <= affected or not selected <= descendants(root["plan"]["subtasks"], requested):
            raise Error(422, "重做范围未覆盖链上标记")
        new_root = {**root, "execution_id": request.execution_id or new_id("EXE"), "round": 2, "status": "PENDING", "outputs": [],
                    "waiting_reason": None, "review_id": request.review_id, "children": [],
                    "replaced_outputs": {sid: c["outputs"] for sid, c in latest.items() if sid in affected}}
        # 沿用不受影响的旧成果和来源，不虚构新的已执行记录。
        for sid, child in latest.items():
            if sid not in affected:
                new_root["children"].append({**child, "reused_from_execution_id": child["execution_id"]})
        await self.verify_order(new_root)
        existing = [r for r in self.store.all("execution") if r["order_id"] == root["order_id"] and r["round"] == 2]
        if existing:
            new_root["execution_id"] = existing[0]["execution_id"]
        return self.store.claim("revise:" + identity, key, request.model_dump(), "execution", new_root["execution_id"], new_root)
