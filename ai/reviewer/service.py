"""只以 Org4 服务身份核验当前验收清单、固定报告原文并提交 AI 票。"""
from time import monotonic
from fastapi import HTTPException

from ai.org3_agents.data import canonical, sha256
from ai.org3_agents.jobs import Worker
from ai.org3_agents.model import InvalidOutput
from ai.org3_agents.transport import KINDS, Mismatch, Pending, commit_once, matches

from .audit import Artifact, inspect


def public(job):
    result = {k: job[k] for k in ("status", "pending_reason", "metrics", "created_at", "updated_at",
                                   "ai_report", "report_hash", "format_retry_exhausted", "reference_only") if k in job}
    result.update({k: job["request"][k] for k in ("review_id", "order_id", "task_id", "round")})
    return result


def vote_body(job):
    report = job["ai_report"]
    if sha256(canonical(report)) != job["report_hash"]:
        raise Pending("本地评审原文与已保存摘要不符")
    body = {k: job["request"][k] for k in ("round", "artifact_manifest_hash")}
    body.update(decision=report["decision"], score=report["total_score"], report_hash=job["report_hash"])
    if report["decision"] == "REJECT" and report["rejected_artifact_ids"]:
        body["rejected_artifact_ids"] = report["rejected_artifact_ids"]
    return body


class Reviewer(Worker):
    def retry_format(self, identity):
        with self._lock:
            if identity in self._running:
                raise HTTPException(409, '评审正在处理中，请稍后刷新')
            job = self.store.get(identity)
            if job.get('submitted') or 'ai_report' in job or not job.get('format_retry_exhausted'):
                raise HTTPException(409, '仅可重试格式纠正已达上限且未投票的评审')
            job.pop('format_retry_exhausted', None)
            job.pop('pending_reason', None)
            self.store.save(job)
            return job

    def accept(self, r, key):
        slot = f'{r["order_id"]}/{r["round"]}'
        return self.store.claim(r["review_id"], slot, None, key, r, create=True)

    def ledger(self, r):
        review = self.remote.get("/reviews/" + r["review_id"])
        if not matches(review, {k: r[k] for k in ("order_id", "review_id", "round", "artifact_manifest_hash")}):
            raise Pending("验收轮次或清单尚未与链上记录一致")
        return review

    def verify(self, r):
        order = self.remote.order(r)
        if (not matches(order, {"status": "REVIEWING", "requirements_hash": r["requirements_hash"],
                                "input_hashes": [i["sha256"] for i in r["input_files"]]})
                or order.get("current_round", r["round"]) != r["round"]):
            raise Pending("订单尚未进入对应轮次或需求、原始输入不匹配")
        review = self.ledger(r)
        allowed_statuses = ('OPEN', 'DISPUTED') if review.get('review_policy') == 'BUYER_V1' else ('OPEN',)
        if (review.get("status") not in allowed_statuses
                or any(v.get("role") == "AI_REVIEWER" for v in review.get("votes", []))):
            raise Pending("验收未开放或已有 AI 票，禁止重复投票")
        if "start_tx_id" in review:
            self.remote.valid_tx(review["start_tx_id"])
        return {item["subtask_id"]: item for item in order["items"]}

    def read_artifact(self, r, items, entry, token):
        aid, version = entry["artifact_id"], entry["version"]
        record = self.remote.evidence(r["order_id"], aid, version)
        item = items.get(record.get("subtask_id"))
        if (not item or record.get("agent_id") != item["agent_id"]
                or record.get("kind") not in KINDS[item["capability"]]
                or record.get("round") not in range(1, r["round"] + 1)
                or record.get("sha256") != entry["sha256"]):
            raise Pending("链上成果与订单分工或本轮清单不一致")
        try:
            meta, content = self.remote.download(r["task_id"], r["file_ids"][aid], token)
        except Mismatch:
            return Artifact(aid, record["kind"], version, "", entry["sha256"], None)
        if (meta.get("artifact_id", aid) != aid or meta.get("version", version) != version
                or meta.get("kind", record["kind"]) != record["kind"]):
            raise Pending("文件映射尚未与清单版本匹配")
        if meta["sha256"] != entry["sha256"] and sha256(content) == entry["sha256"]:
            raise Pending("文件元数据摘要与原件不一致，等待平台复核")
        return Artifact(aid, record["kind"], version, meta["filename"], entry["sha256"], content)

    def evaluate(self, r, token):
        items = self.verify(r)
        raw = r["input_files"][0]
        try:
            meta, original = self.remote.download(r["task_id"], raw["file_id"], token)
        except Mismatch:
            raise Pending("无法获取已锁定的原表，等待核验") from None
        if not matches(meta, raw) or sha256(original) != raw["sha256"]:
            raise Pending("未取得与锁定摘要一致的原表，暂停复算")
        files = [self.read_artifact(r, items, row, token) for row in r["manifest"]]
        result = inspect(original, raw["filename"], [s["capability"] for s in items.values()],
                         files, {k: r[k] for k in ("description", "requirements")})
        result.update({k: r[k] for k in ("review_id", "order_id", "round", "artifact_manifest_hash",
                                         "requirements_hash")})
        return result

    def lookup_vote(self, r):
        review = self.ledger(r)
        votes = [v for v in review.get("votes", []) if v.get("role") == "AI_REVIEWER"]
        if len(votes) != 1:
            raise Pending("暂未查到本轮唯一的 AI 票")
        return {"round": review["round"], "artifact_manifest_hash": review["artifact_manifest_hash"], **votes[0]}

    def process(self, job, token):
        r = job["request"]
        if job.get('format_retry_exhausted'):
            raise Pending(job['pending_reason'])
        if "ai_report" not in job:
            start = monotonic()
            try:
                report = self.evaluate(r, token)
            except InvalidOutput:
                job['format_retry_exhausted'] = True
                raise
            job.update(ai_report=report, report_hash=sha256(canonical(report)))
            job["metrics"]["duration_ms"] = round((monotonic() - start) * 1000)
            self.store.save(job)
        if self.ledger(r).get('review_policy') == 'BUYER_V1':
            job['reference_only'] = True
            job['status'] = 'COMPLETED'
            return
        if not job.get("submitted"):
            self.verify(r)
        commit_once(self.remote, self.store, job, path=f'/reviews/{job["id"]}/votes',
                    key=job["id"] + "-ai-vote", body=vote_body(job), business_id=job["id"],
                    lookup=lambda: self.lookup_vote(r))
        job["status"] = "COMPLETED"
