"""Org2 执行、授权订单核验和可恢复的存证提交。"""

import hashlib
import re
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from threading import Lock

from ai.org2_agents.sales import DataError, analyze, clean, cleaned_csv, json_bytes, read_table
from ai.org2_agents.transport import NotSubmitted, Pending, gateway_key, segment

BINDING_DEFINITIONS = {
    "org2-cleaning": {"capabilities": ["data_cleaning"], "supported_inputs": ["csv", "xlsx"],
                      "supported_outputs": ["csv", "json"]},
    "org2-analysis": {"capabilities": ["data_analysis"], "supported_inputs": ["csv", "xlsx"],
                      "supported_outputs": ["json"]},
}

class Rejected(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(content):
    return hashlib.sha256(content).hexdigest()


class Service:
    def __init__(self, store, transport, agents=None):
        self.store, self.transport = store, transport
        self.agents = {} if agents is None else agents
        self.binding_org = "ORG-002" if agents is None else None
        self.binding_definitions = BINDING_DEFINITIONS
        self.bindings_ready = agents is not None
        self.worker_lock = Lock()

    def verify_order(self, agent_id, request):
        r = request
        order = self.transport.get("gateway", "/orders/" + segment(r["order_id"]))
        if any(order.get(k) != r[k] for k in ("order_id", "task_id", "plan_id")):
            raise Rejected("订单与执行任务不一致")
        expected_status = "ESCROWED" if r["round"] == 1 else "REVISING"
        if order.get("status") != expected_status:
            raise Rejected("订单未有效托管、已结束或轮次不符")
        tx_id = order.get("escrow_tx_id")
        if not isinstance(tx_id, str) or not tx_id:
            raise Pending("订单托管交易待核验")
        tx = self.transport.get("gateway", "/transactions/" + segment(tx_id))
        if tx.get("validation_status") != "VALID":
            raise Pending("托管交易尚未确认 VALID")
        items = [x for x in order.get("items", []) if x.get("subtask_id") == r["subtask_id"]]
        agent = self.agents[agent_id]
        if len(items) != 1 or any(items[0].get(k) != v for k, v in {
            "agent_id": agent_id, "org_id": "ORG-002", "capability": agent["capabilities"][0],
        }.items()):
            raise Rejected("子任务未购买对应 Org2 能力")
        if r["attempt"] == 2:
            previous = self.transport.get("gateway", f'/orders/{segment(r["order_id"])}/failures/{r["round"]}/{segment(r["subtask_id"])}/1')
            if (previous.get("validation_status") != "VALID" or not previous.get("execution_id")
                    or previous.get("execution_id") == r["execution_id"]):
                raise Rejected("重试前必须有另一个子执行的有效首次失败记录")
        return order, items[0]

    def accept(self, agent_id, request, key):
        fingerprint = digest(json_bytes({"agent_id": agent_id, **request}))
        old = self.store.get(request["execution_id"])
        if old is not None:
            return self.store.claim(old, key, fingerprint)
        self.verify_order(agent_id, request)
        job = {"execution_id": request["execution_id"], "agent_id": agent_id,
               "request": request, "status": "PENDING", "outputs": [], "checkpoints": {},
               "created_at": now(), "updated_at": now(), "metrics": {"duration_ms": 0}}
        return self.store.claim(job, key, fingerprint)

    def persist(self, job):
        job["updated_at"] = now()
        self.store.save(job)

    def _input(self, r, order, item):
        metadata, content = self.transport.download(r["input_files"][0])
        sha = digest(content)
        if metadata.get("task_id") != r["task_id"] or metadata.get("sha256") != sha:
            raise Rejected("输入文件归属或 SHA-256 不匹配")
        dependencies = item.get("dependencies", [])
        if dependencies:
            if metadata.get("subtask_id") not in dependencies or metadata.get("kind") != "cleaned_table":
                raise Rejected("统计输入不是已购前置清洗成果")
            evidence = self.transport.get("gateway", f'/orders/{segment(r["order_id"])}/evidence/{segment(metadata["artifact_id"])}/{metadata["version"]}')
            if any(evidence.get(k) != v for k, v in {
                "sha256": sha, "subtask_id": metadata["subtask_id"], "order_id": r["order_id"],
                "artifact_id": metadata["artifact_id"], "version": metadata["version"], "kind": "cleaned_table",
            }.items()):
                raise Rejected("前置成果与链上存证不一致")
        elif sha not in order.get("input_hashes", []):
            raise Rejected("原始文件不在订单锁定输入中")
        return content, metadata["filename"]

    def _target(self, job, kind):
        r = job["request"]
        if r["round"] == 1:
            return {"version": 1}
        path = f'/tasks/{segment(r["task_id"])}/artifacts'
        candidates, cursor = [], None
        seen_cursors = set()
        for _ in range(100):
            listing = self.transport.get("backend", path + ("?cursor=" + segment(cursor) if cursor else ""))
            candidates.extend(x for x in listing["items"] if x.get("subtask_id") == r["subtask_id"] and x.get("kind") == kind)
            cursor = listing.get("next_cursor")
            if not cursor:
                break
            if cursor in seen_cursors:
                raise Pending("成果查询分页游标重复")
            seen_cursors.add(cursor)
        else:
            raise Pending("成果查询超过分页限制")
        if not candidates:
            raise Pending("重做尚未取得上一版成果映射，请与后端核对")
        original = max(candidates, key=lambda x: x["version"])
        self._validate_output(original)
        return {"artifact_id": original["artifact_id"], "version": original["version"] + 1}

    @staticmethod
    def _validate_output(output):
        for key in ("artifact_id",):
            if not isinstance(output.get(key), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", output[key]):
                raise Pending("外部成果标识格式无效")
        if type(output.get("version")) is not int or not 1 <= output["version"] < 2**31:
            raise Pending("外部成果版本格式无效")

    def _evidence(self, job, output):
        r = job["request"]
        path = f'/orders/{segment(r["order_id"])}/evidence'
        expected = {k: output[k] for k in ("artifact_id", "version", "sha256", "kind")}
        expected.update(round=r["round"], subtask_id=r["subtask_id"], agent_id=job["agent_id"])
        if not output.get("submitted"):
            self.verify_order(job["agent_id"], r)
            key = gateway_key(output.get("submission_key", r["execution_id"] + "-evidence-" + output["kind"]))
            output["submission_key"] = key
            output["submitted"] = True
            self.persist(job)
            try:
                result = self.transport.post("gateway", path, expected, key)
            except NotSubmitted:
                output["submitted"] = False
                self.persist(job)
                raise
        else:
            result = self.transport.get("gateway", f'{path}/{segment(output["artifact_id"])}/{output["version"]}')
            if any(result.get(k) != v for k, v in expected.items()):
                raise Pending("成果存证尚未查到匹配的有效业务记录")
        if result.get("tx_id"):
            output["tx_id"] = result["tx_id"]
            self.persist(job)
        if not self._confirmed_submission(result, output.get("tx_id")):
            raise Pending("成果存证交易待核验")
        output["committed"] = True
        self.persist(job)

    def _confirmed_submission(self, result, tx_id):
        if not tx_id:
            return False
        # 按业务键查询返回的是存证/失败记录，交易有效性需按交易号单独查询。
        if "validation_status" not in result:
            result = self.transport.get("gateway", "/transactions/" + segment(tx_id))
            if result.get("tx_id", tx_id) != tx_id:
                raise Pending("交易回查编号不一致")
        return result.get("validation_status") == "VALID"

    def _failure(self, job):
        r = job["request"]
        path = f'/orders/{segment(r["order_id"])}/failure'
        expected = {k: r[k] for k in ("round", "subtask_id", "attempt", "execution_id")}
        if not job.get("failure_submitted"):
            key = gateway_key(job.get("failure_key", r["execution_id"] + "-failure"))
            job["failure_key"] = key
            job["failure_submitted"] = True
            self.persist(job)
            try:
                result = self.transport.post("gateway", path, {**expected, "error_code": "INVALID_SALES_DATA"}, key)
            except NotSubmitted:
                job["failure_submitted"] = False
                self.persist(job)
                raise
        else:
            result = self.transport.get("gateway", f'/orders/{segment(r["order_id"])}/failures/{r["round"]}/{segment(r["subtask_id"])}/{r["attempt"]}')
            if any(result.get(k) != v for k, v in expected.items()):
                raise Pending("执行失败记录待核验")
        if result.get("tx_id"):
            job["failure_tx_id"] = result["tx_id"]
            self.persist(job)
        if not self._confirmed_submission(result, job.get("failure_tx_id")):
            raise Pending("失败交易尚未确认 VALID，不计失败次数")
        job["status"] = "FAILED"
        self.persist(job)

    def run(self, execution_id, token=None):
        grant = self.transport.file_grant(token) if hasattr(self.transport, "file_grant") else nullcontext()
        with self.worker_lock, grant:
            job = self.store.get(execution_id)
            if not job or job["status"] in {"COMPLETED", "FAILED"}:
                return
            try:
                job.pop("pending_reason", None)
                if job.get("error_code"):
                    self._failure(job)
                    return
                r = job["request"]
                job["status"] = "RUNNING"
                self.persist(job)
                is_cleaning = self.agents[job["agent_id"]]["capabilities"] == ["data_cleaning"]
                kinds = ["cleaned_table", "change_log"] if is_cleaning else ["analysis"]
                if not all(kind in job["checkpoints"] and "output" in job["checkpoints"][kind] for kind in kinds):
                    order, item = self.verify_order(job["agent_id"], r)
                    content, filename = self._input(r, order, item)
                    started = time.monotonic()
                    rows = read_table(content, filename)
                    if self.agents[job["agent_id"]]["capabilities"] == ["data_cleaning"]:
                        valid, changes = clean(rows)
                        changes["source_sha256"] = digest(content)
                        generated = [("cleaned_table", "cleaned.csv", cleaned_csv(valid)),
                                     ("change_log", "changes.json", json_bytes(changes))]
                        job["metrics"].update(input_rows=len(rows), valid_rows=len(valid), excluded_rows=changes["excluded_rows"])
                    else:
                        analysis = analyze(rows)
                        analysis["source_sha256"] = digest(content)
                        generated = [("analysis", "analysis.json", json_bytes(analysis))]
                        job["metrics"].update(input_rows=len(rows), valid_rows=analysis["valid_rows"])
                    job["metrics"]["duration_ms"] = int((time.monotonic() - started) * 1000)
                    for kind, filename, data in generated:
                        checkpoint = job["checkpoints"].setdefault(kind, {})
                        if "output" in checkpoint:
                            continue
                        if "target" not in checkpoint:
                            checkpoint["target"] = self._target(job, kind)
                            self.persist(job)
                        target = checkpoint["target"]
                        fields = {"task_id": r["task_id"], "execution_id": execution_id, "kind": kind, **target}
                        result = self.transport.upload(data, filename, fields, execution_id + ":upload:" + kind)
                        if result.get("sha256") != digest(data) or not all(result.get(k) for k in ("file_id", "artifact_id")):
                            raise Pending("成果上传摘要或文件标识待核验")
                        self._validate_output({**result, "version": target["version"]})
                        if not isinstance(result["file_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", result["file_id"]):
                            raise Pending("外部文件标识格式无效")
                        if target.get("artifact_id") and target["artifact_id"] != result["artifact_id"]:
                            raise Pending("重做成果编号未沿用原版本")
                        output = {k: result[k] for k in ("file_id", "artifact_id", "sha256")}
                        output.update(filename=filename, kind=kind, version=target["version"])
                        checkpoint["output"] = output
                        job["outputs"].append(output)
                        self.persist(job)
                for output in job["outputs"]:
                    if not output.get("committed"):
                        self._evidence(job, output)
                job["status"] = "COMPLETED"
                self.persist(job)
            except DataError as exc:
                job["error_code"] = "INVALID_SALES_DATA"
                job["error_message"] = str(exc)
                self.persist(job)
                try:
                    self._failure(job)
                except Pending as pending:
                    job["pending_reason"] = str(pending)
                    self.persist(job)
                except Exception:
                    job["pending_reason"] = "失败记录回查异常，需要检查适配配置"
                    self.persist(job)
            except (Pending, Rejected) as exc:
                job["pending_reason"] = str(exc)
                self.persist(job)
            except Exception:
                job["pending_reason"] = "服务处理异常，需要检查适配配置后回查"
                self.persist(job)


def public_job(job):
    fields = ("execution_id", "agent_id", "status", "created_at", "updated_at", "metrics",
              "failure_tx_id", "error_code", "error_message", "pending_reason")
    result = {k: job[k] for k in fields if k in job}
    result.update({k: job["request"][k] for k in ("task_id", "order_id", "plan_id", "subtask_id", "parent_execution_id", "round", "attempt")})
    result["outputs"] = [{k: v for k, v in o.items() if k not in {"submitted", "committed", "submission_key"}}
                         for o in job["outputs"] if o.get("committed")]
    return result
