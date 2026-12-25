from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.domain.plans import snapshot
from backend.app.services.audit import audit
from backend.app.services.decorators import Scope, idempotent, transactional
from backend.app.services.ports import Requests
from backend.app.services.results import ResultRepository
from backend.app.services.quotes import check_offers, proposals
from backend.app.services.tasks import TaskRepository, owned_task


class PlanRepository(Protocol):
    def latest(self, task_id: str) -> Json | None: ...
    def start(self, draft: Json) -> None: ...
    def agents(self, ids: set[str]) -> dict[str, Json]: ...
    def complete(self, plan_id: str, fields: Json) -> None: ...
    def page(self, task_id: str, before: int | None, limit: int) -> list[Json]: ...
    def statuses(self, plan_id: str) -> dict[str, str]: ...


class PlansUnit(Protocol):
    plans: PlanRepository
    results: ResultRepository
    tasks: TaskRepository
    requests: Requests


def _inputs(task: Json) -> Json:
    return {
        field: task[field] for field in ("description", "requirements", "input_files")
    }


def _view(plan: Json) -> Json:
    return {
        **{key: value for key, value in plan.items() if key != "plan_content"},
        **plan["plan_content"],
    }


class Plans:
    def __init__(self, uow: Callable[[], AbstractContextManager[PlansUnit]]):
        self.uow = uow

    @audit("task.plan")
    @transactional
    def request(
        self, u: PlansUnit, actor: Actor, key: str, task_id: str, revision: int
    ) -> Json:
        task = owned_task(u.tasks, actor, task_id, lock=True)
        scope = Scope(actor.user_id, "task.plan", key)
        plan_id = new_id("PLN")
        request_hash = digest({"task_id": task_id, "revision": revision})

        @idempotent(u.requests, scope, request_hash, plan_id)
        def start() -> Json:
            previous = u.plans.latest(task_id)
            # 托管无效后任务已回到 PLANNING，只有上一版已失效才可重新发起。
            retry = (
                task["status"] == "PLANNING"
                and previous
                and previous["status"] == "SUPERSEDED"
            )
            if (
                type(revision) is not int
                or revision != task["revision"]
                or (task["status"] not in ("DRAFT", "QUOTED") and not retry)
            ):
                raise Error(409, "任务版本或状态已变更")
            u.tasks.supersede(task_id)
            u.plans.start(
                {
                    "task_id": task_id,
                    "task_revision": revision,
                    "plan_id": plan_id,
                    "version": previous["version"] + 1 if previous else 1,
                    "status": "DRAFT",
                    "total_amount": 0,
                    "plan_content": {**_inputs(task), "subtasks": []},
                }
            )
            u.tasks.set_status(task_id, "PLANNING")
            return {"task_id": task_id, "plan_id": plan_id, "status": "PLANNING"}

        return start()

    @audit("plan.fail")
    @transactional
    def fail(self, u: PlansUnit, task_id: str, plan_id: str, reason: str | None = None) -> None:
        """只撤回当前版本的待规划请求，过期回执不得覆盖新方案。"""
        task = u.tasks.get(task_id, lock=True)
        plan = u.plans.latest(task_id)
        if (
            task["status"] == "PLANNING" and plan and plan["plan_id"] == plan_id
            and plan["status"] == "DRAFT" and plan["task_revision"] == task["revision"]
        ):
            if isinstance(reason, str):
                u.plans.complete(plan_id, {'plan_content': {**plan['plan_content'], 'reason': reason[:1024]}})
            u.tasks.supersede(task_id)
            u.tasks.set_status(task_id, "DRAFT")
            u.results.event(task_id, "TASK_PLANNING", {"plan_id": plan_id, "status": "FAILED"})

    @audit("plan.save")
    @transactional
    def save(
        self,
        u: PlansUnit,
        task_id: str,
        plan_id: str,
        task_revision: int,
        subtasks: list[Json],
        *,
        total_amount: int | None = None,
        plan_hash: str | None = None,
    ) -> Json:
        """供 01/04 在验证来源后调用，不接受外部传入的需求或文件摘要。"""
        parts = proposals(subtasks)
        task = u.tasks.get(task_id, lock=True)
        plan = u.plans.latest(task_id)
        inputs = _inputs(task)
        if (
            not plan
            or plan["plan_id"] != plan_id
            or type(task_revision) is not int
            or task_revision != plan["task_revision"]
            or task_revision != task["revision"]
            or inputs != _inputs(plan["plan_content"])
            or plan["status"] == "SUPERSEDED"
        ):
            raise Error(409, "规划结果已过期")
        quoted = all(p["accepted"] for p in parts)
        quote = (
            snapshot(task, plan_id, parts)
            if quoted
            else {"total_amount": 0, "plan_hash": None}
        )
        if (
            total_amount is not None
            and (
                type(total_amount) is not int
                or total_amount != quote["total_amount"]
            )
        ) or (plan_hash is not None and plan_hash != quote["plan_hash"]):
            raise Error(422, "规划结果总额或摘要不匹配", 3001)
        if plan["plan_content"]["subtasks"] == parts:
            return _view(plan)
        if task["status"] != "PLANNING" or plan["status"] != "DRAFT":
            raise Error(409, "不能覆盖已有规划结果")
        agents = u.plans.agents({p["agent_id"] for p in parts if p["agent_id"]})
        check_offers(parts, agents)
        fields = {
            "plan_content": {**inputs, "subtasks": parts},
            "plan_hash": quote["plan_hash"],
            "total_amount": quote["total_amount"],
            "status": "QUOTED" if quoted else "DRAFT",
        }
        u.plans.complete(plan_id, fields)
        u.tasks.set_status(task_id, fields["status"])
        return _view({**plan, **fields})

    @transactional
    def page(
        self, u: PlansUnit, actor: Actor, task_id: str, cursor: str | None, limit: int
    ) -> Json:
        if cursor is not None and not (
            cursor.isascii()
            and cursor.isdigit()
            and len(cursor) <= 10
            and 1 <= int(cursor) < 2**31
        ):
            raise Error(422, "方案游标无效")
        owned_task(u.tasks, actor, task_id)
        rows = u.plans.page(task_id, int(cursor) if cursor else None, limit + 1)
        return {
            "items": [_view(plan) for plan in rows[:limit]],
            "next_cursor": str(rows[limit - 1]["version"])
            if len(rows) > limit
            else None,
        }

    @transactional
    def subtasks(
        self, u: PlansUnit, actor: Actor, task_id: str, cursor: str | None, limit: int
    ) -> Json:
        owned_task(u.tasks, actor, task_id)
        plan = u.plans.latest(task_id)
        parts = (
            plan["plan_content"]["subtasks"]
            if plan and plan["status"] != "SUPERSEDED"
            else []
        )
        ids = [part["subtask_id"] for part in parts]
        if cursor is not None and cursor not in ids:
            raise Error(422, "子任务游标已失效")
        start = ids.index(cursor) + 1 if cursor else 0
        end = start + limit
        statuses = u.plans.statuses(plan["plan_id"]) if parts else {}
        return {
            "items": [
                {
                    **part,
                    "plan_id": plan["plan_id"],
                    "status": statuses[part["subtask_id"]],
                }
                for part in parts[start:end]
            ],
            "next_cursor": ids[end - 1] if len(parts) > end else None,
        }
