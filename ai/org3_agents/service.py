"""Org3 执行与交付。先核验已购依赖，再生成、上传、签署本组织成果。"""
import os
from importlib.util import find_spec
from time import monotonic

from fastapi import HTTPException

from .chart import chart_png, check_chart, font_path
from .data import Analysis, Insights, excluded_rows, read_json, sha256
from .jobs import Worker
from .model import InvalidOutput, suggest
from .report import report_pdf
from .transport import KINDS, Mismatch, Pending, commit_once, matches, resource

SERVICES = {
    "visualization": ("ChartBot", "charts.png", 150),
    "insight": ("InsightAI", "insight.md", 200),
    "report": ("ReportGPT", "report.pdf", 250),
}

BINDING_DEFINITIONS = {
    "org3-chart": {"capabilities": ["visualization"], "owner_msp": "Org3MSP",
                   "supported_inputs": ["json"], "supported_outputs": ["png"]},
    "org3-insight": {"capabilities": ["insight"], "owner_msp": "Org3MSP",
                     "supported_inputs": ["json"], "supported_outputs": ["md"]},
    "org3-report": {"capabilities": ["report"], "owner_msp": "Org3MSP",
                    "supported_inputs": ["json"], "supported_outputs": ["pdf"]},
}


def _kind(raw):
    # 04 当前的受限文件详情不带 kind。按内容区分已授权依赖，不能信任文件名或数组顺序。
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "chart"
    if raw.startswith("# 经营建议\n".encode()):
        return "insight"
    obj = read_json(raw)
    if isinstance(obj, dict):
        if "currency" in obj and "total_fen" in obj:
            return "analysis"
        if "changes" in obj and "excluded_rows" in obj:
            return "change_log"
    raise ValueError("无法识别的输入")


def _failure_path(r, attempt):
    return f'/orders/{r["order_id"]}/failures/{r["round"]}/{r["subtask_id"]}/{attempt}'


def public(job):
    request = job["request"]
    result = {k: job[k] for k in ("status", "created_at", "updated_at", "metrics", "pending_reason",
                                   "error_code", "error_message", "failure_tx_id") if k in job}
    result.update({k: request[k] for k in ("execution_id", "task_id", "plan_id", "order_id",
                   "subtask_id", "parent_execution_id", "round", "attempt")})
    result.update(agent_id=job["owner"], outputs=[job["output"]] if job["status"] == "COMPLETED" else [])
    return result


class Generator(Worker):
    def __init__(self, store, remote, agents=None):
        super().__init__(store, remote)
        self.agents = {} if agents is None else agents
        self.binding_org = "ORG-003" if agents is None else None
        self.binding_definitions = BINDING_DEFINITIONS
        self.bindings_ready = agents is not None

    def agent(self, identity):
        agent = self.agents.get(identity)
        if not agent:
            raise HTTPException(404, "未登记该 Org3 智能体")
        status = "BUSY" if self.store.active(identity) else "AVAILABLE"
        capability = agent["capabilities"][0]
        if capability == "insight":
            if not find_spec("shared.llm") or not all(os.getenv(k) for k in ("LLM_MODEL", "LLM_API_KEY", "LLM_BASE_URL")):
                status = "OFFLINE"
        else:
            try:
                font_path()
            except OSError:
                status = "OFFLINE"
        return {**agent, "status": status}

    def verify(self, identity, r):
        order = self.remote.order(r)
        state = "ESCROWED" if r["round"] == 1 else "REVISING"
        if not matches(order, {"plan_id": r["plan_id"], "status": state}):
            raise HTTPException(409, "订单方案或轮次不允许执行")
        if r["round"] == 2 and r["subtask_id"] not in order.get("redo_subtask_ids", []):
            raise HTTPException(409, "不属于本轮免费重做范围")
        items = {item["subtask_id"]: item for item in order["items"]}
        agent = self.agents[identity]
        cap = agent["capabilities"][0]
        item = items.get(r["subtask_id"])
        if not matches(item, {"org_id": "ORG-003", "agent_id": identity, "capability": cap}):
            raise HTTPException(403, "订单未向此智能体购买该服务")
        selected = {i["capability"]: i["subtask_id"] for i in items.values()}
        applied = {"data_analysis"}
        if cap == "report":
            applied |= {"insight", "visualization"} & selected.keys()
        if "data_analysis" not in selected or set(item["dependencies"]) != {selected[c] for c in applied}:
            raise HTTPException(422, "锁定的分析、图表或建议依赖不完整")
        needed = {KINDS[c][0]: selected[c] for c in applied}
        if cap == "report" and "data_cleaning" in selected:
            needed["change_log"] = selected["data_cleaning"]
        if len(needed) != len(r["input_files"]):
            # 缺少依赖时不占用幂等键，调度可以补齐后再发。
            raise HTTPException(422, "本次执行需要的已授权文件为 " + ", ".join(sorted(needed)))
        if r["attempt"] == 2:
            first = self.remote.get(_failure_path(r, 1))
            if (not matches(first, {"order_id": r["order_id"], "subtask_id": r["subtask_id"],
                                    "round": r["round"], "attempt": 1})
                    or resource(first.get("execution_id")) == r["execution_id"]):
                raise HTTPException(409, "必须使用新子执行编号重试已确认的首次失败")
            self.remote.valid_tx(first.get("tx_id"))
        return needed, order["input_hashes"]

    def accept(self, identity, r, key):
        eid = r["execution_id"]
        if eid == r["parent_execution_id"] or len(set(r["input_files"])) != len(r["input_files"]):
            raise HTTPException(422, "子执行与根执行必须不同，输入文件不得重复")
        slot = f'{r["order_id"]}/{r["subtask_id"]}/{r["round"]}/{r["attempt"]}'
        args = (eid, slot, identity, key, r)
        if existing := self.store.claim(*args):
            return existing
        # 忙碌检查与幂等重放必须在同一数据库事务内完成，避免并发重发被误拒。
        if self.agent(identity)["status"] == "OFFLINE":
            raise HTTPException(503, "智能体离线")
        self.verify(identity, r)
        return self.store.claim(*args, create=True)

    def inputs(self, r, token, needed):
        files = {}
        for fid in r["input_files"]:
            meta, raw = self.remote.download(r["task_id"], fid, token)
            if sha256(raw) != meta["sha256"]:
                raise Pending("前置文件摘要不符，请回查原件")
            kind = _kind(raw)
            if (kind not in needed or kind in files or meta.get("kind", kind) != kind
                    or meta.get("subtask_id", needed[kind]) != needed[kind]):
                raise Pending("输入与已购依赖不符")
            if "artifact_id" in meta or "version" in meta:
                record = self.remote.evidence(r["order_id"], meta.get("artifact_id"), meta.get("version"))
                if not matches(record, {"subtask_id": needed[kind], "kind": kind, "sha256": meta["sha256"]}):
                    raise Pending("前置存证与文件不匹配")
            files[kind] = raw
        if files.keys() != needed.keys():
            raise Pending("等待授权补齐前置文件 " + ", ".join(sorted(needed.keys() - files.keys())))
        return files

    def generate(self, job, token, needed, input_hashes):
        r = job["request"]
        capability = self.agents[job["owner"]]["capabilities"][0]
        inputs = self.inputs(r, token, needed)
        start = monotonic()
        raw = inputs["analysis"]
        data = Analysis.model_validate(read_json(raw))
        digest = sha256(raw)
        if capability == "visualization":
            content = chart_png(data, digest)
        elif capability == "insight":
            advice, config = suggest(data, r["requirements"])
            job["metrics"].update(config)
            content = advice.markdown(data, digest)
        else:
            chart, advice = inputs.get("chart"), None
            if chart is not None:
                check_chart(chart, data, digest)
            if "insight" in inputs:
                advice = Insights.parse(inputs["insight"], data, digest)
            dropped = 0
            if "change_log" in inputs:
                changes = read_json(inputs["change_log"])
                if "source_sha256" in changes and changes["source_sha256"] not in input_hashes:
                    raise Pending("清洗记录不属于订单锁定的原表")
                dropped = excluded_rows(changes, data.valid_rows)
            content = report_pdf(data, digest, dropped, chart, advice)
        job["metrics"].update(valid_rows=data.valid_rows, analysis_sha256=digest,
                              duration_ms=round((monotonic() - start) * 1000))
        return content

    def upload(self, job, token, content):
        r = job["request"]
        capability = self.agents[job["owner"]]["capabilities"][0]
        filename, kind = SERVICES[capability][1], KINDS[capability][0]
        fields = {"task_id": r["task_id"], "execution_id": job["id"], "kind": kind, "version": 1}
        if r["round"] == 2:
            previous = self.store.previous(r["order_id"], r["subtask_id"])
            fields.update(version=previous["version"] + 1, artifact_id=previous["artifact_id"])
        result = self.remote.upload(fields, filename, content, token)
        if (result.get("sha256") != sha256(content) or result.get("version", fields["version"]) != fields["version"]
                or result.get("kind", kind) != kind or ("artifact_id" in fields and result.get("artifact_id") != fields["artifact_id"])):
            raise Pending("上传结果未绑定正确摘要或原成果版本")
        job["output"] = {"filename": filename, "file_id": resource(result.get("file_id")),
                         "artifact_id": resource(result.get("artifact_id")), "kind": kind,
                         "version": fields["version"], "sha256": result["sha256"]}
        self.store.save(job)

    def process(self, job, token):
        r = job["request"]
        if not job.get("submitted"):
            needed, input_hashes = self.verify(job["owner"], r)
            if "output" not in job and "error_code" not in job:
                payload = self.store.payload(job["id"])
                if payload is None:
                    try:
                        payload = self.generate(job, token, needed, input_hashes)
                        self.store.save(job, payload)
                    except Mismatch:
                        raise Pending("前置文件摘要不符，等待回查") from None
                    except InvalidOutput:
                        job.update(error_code="INVALID_INSIGHT", error_message="经营建议未通过数值依据与格式校验")
                        self.store.save(job)
                    except (ValueError, RecursionError):
                        job.update(error_code="INVALID_INPUT", error_message="已授权的统计或前置成果内容不合规")
                        self.store.save(job)
                if payload is not None:
                    self.upload(job, token, payload)
            # 文件生成可能长于一次状态更新，签名前再次核验订单和分工。
            self.verify(job["owner"], r)
        order = r["order_id"]
        if "error_code" in job:
            body = {k: r[k] for k in ("round", "subtask_id", "attempt", "execution_id")}
            body["error_code"] = job["error_code"]
            tx = commit_once(self.remote, self.store, job, path=f"/orders/{order}/failure", body=body,
                             key=job["id"] + "-failure", business_id=order,
                             lookup=lambda: self.remote.get(_failure_path(r, r["attempt"])))
            job.update(status="FAILED", failure_tx_id=tx)
        else:
            output = job["output"]
            body = {k: output[k] for k in ("artifact_id", "version", "sha256", "kind")}
            body.update(agent_id=job["owner"], subtask_id=r["subtask_id"], round=r["round"])
            output["tx_id"] = commit_once(
                self.remote, self.store, job, path=f"/orders/{order}/evidence", body=body,
                key=job["id"] + "-evidence", business_id=order,
                lookup=lambda: self.remote.evidence(order, output["artifact_id"], output["version"]))
            job["status"] = "COMPLETED"
