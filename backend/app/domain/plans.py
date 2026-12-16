from graphlib import CycleError, TopologicalSorter

from backend.app.domain.common import Error, Json, digest

MAX_POINTS = (1 << 53) - 1
ITEM_FIELDS = (
    "subtask_id",
    "agent_id",
    "org_id",
    "capability",
    "price",
    "dependencies",
)


def snapshot(task: Json, plan_id: str, subtasks: list[Json]) -> Json:
    """按文档 04 锁价字段复算，不排序输入、子任务或依赖。"""
    if not subtasks or any(
        type(part["price"]) is not int or not 0 <= part["price"] <= MAX_POINTS
        for part in subtasks
    ):
        raise Error(422, "无效分项报价", 3001)
    total = sum(part["price"] for part in subtasks)
    if total > MAX_POINTS:
        raise Error(422, "总额超过安全整数范围", 3001)
    fields = {
        "task_id": task["task_id"],
        "task_revision": task["revision"],
        "plan_id": plan_id,
        "requirements_hash": digest(
            {k: task[k] for k in ("description", "requirements")}
        ),
        "input_hashes": [f["sha256"] for f in task["input_files"]],
        "items": [{key: part[key] for key in ITEM_FIELDS} for part in subtasks],
        "total_amount": total,
    }
    return {**fields, "plan_hash": digest(fields)}


def check_dependencies(parts: list[Json]) -> None:
    graph = {part["subtask_id"]: part["dependencies"] for part in parts}
    if len(graph) != len(parts) or any(
        len(deps) != len(set(deps)) or not set(deps) <= graph.keys()
        for deps in graph.values()
    ):
        raise Error(422, "子任务编号或依赖不唯一，或依赖不存在", 3001)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise Error(422, "子任务存在循环依赖", 3001) from exc
