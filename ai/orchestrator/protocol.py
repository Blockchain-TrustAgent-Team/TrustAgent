"""与文档 04 及后端独立复算相同的快照，保留所有数组顺序。"""
import hashlib
import json
from graphlib import CycleError, TopologicalSorter
from uuid import uuid4

from ai.orchestrator.models import MAX_POINTS

CAPS = ("data_cleaning", "data_analysis", "visualization", "insight", "report")
NAMES = dict(zip(CAPS, ("清洗数据", "统计销售数据", "生成图表", "生成经营建议", "生成中文报告")))
KINDS = dict(zip(CAPS, ({"cleaned_table", "change_log"}, {"analysis"}, {"chart"}, {"insight"}, {"report"})))
ITEM_FIELDS = ("subtask_id", "agent_id", "org_id", "capability", "price", "dependencies")


class Error(Exception):
    def __init__(self, status, message, code=3001):
        self.status, self.message, self.code = status, message, code
        super().__init__(message)


def new_id(prefix):
    return f"{prefix}-{uuid4()}"


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf8")).hexdigest()


def check_graph(parts):
    graph = {p["subtask_id"]: p["dependencies"] for p in parts}
    if len(graph) != len(parts) or any(len(d) != len(set(d)) or not set(d) <= graph.keys() for d in graph.values()):
        raise Error(422, "依赖不存在或子任务、依赖重复")
    if len({p["capability"] for p in parts}) != len(parts):
        raise Error(422, "首版每种能力只允许一个子任务")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise Error(422, "拒绝循环依赖") from exc


def snapshot(plan):
    parts = plan["subtasks"]
    check_graph(parts)
    if not parts or any(not p["accepted"] or not p["agent_id"] or not p["org_id"] or type(p["price"]) is not int
                        or not 0 <= p["price"] <= MAX_POINTS for p in parts):
        raise Error(422, "方案包含未接单或无效价格")
    total = sum(p["price"] for p in parts)
    if total > MAX_POINTS:
        raise Error(422, "总价超过安全整数范围")
    fields = {
        "task_id": plan["task_id"], "task_revision": plan["task_revision"], "plan_id": plan["plan_id"],
        "requirements_hash": digest({k: plan[k] for k in ("description", "requirements")}),
        "input_hashes": [f["sha256"] for f in plan["input_files"]],
        "items": [{k: p[k] for k in ITEM_FIELDS} for p in parts], "total_amount": total,
    }
    return {**fields, "plan_hash": digest(fields)}


def descendants(parts, selected):
    affected = set(selected)
    if not affected or not affected <= {p["subtask_id"] for p in parts}:
        raise Error(422, "重做项不属于本订单")
    while True:
        expanded = affected | {p["subtask_id"] for p in parts if affected.intersection(p["dependencies"])}
        if expanded == affected:
            return affected
        affected = expanded
