from sqlalchemy import select, tuple_, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json
from backend.app.models import BlockchainTransaction, Execution, File, Order, Review, Task, TaskPlan
from backend.app.repositories.common import as_dict


class TasksRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, fields: Json) -> None:
        self.session.add(Task(**fields))
        self.session.flush()

    def _details(self, rows: list[Task]) -> list[Json]:
        file_ids = [fid for row in rows for fid in row.input_file_ids]
        if not rows:
            return []
        files = {
            (f.task_id, f.owner_id, f.file_id): {
                "file_id": f.file_id,
                "filename": f.filename,
                "sha256": f.sha256,
            }
            for f in self.session.execute(
                select(
                    File.task_id,
                    File.owner_id,
                    File.file_id,
                    File.filename,
                    File.sha256,
                ).where(File.file_id.in_(file_ids))
            )
        }
        active = dict(self.session.execute(
            select(Order.task_id, Order.order_id).where(
                Order.task_id.in_([row.task_id for row in rows]), Order.status != "INVALID"
            )
        ).all())
        reviews = dict(self.session.execute(
            select(Review.order_id, Review.review_id).where(Review.order_id.in_(active.values()))
            .order_by(Review.round)
        ).all())
        revising = [active[r.task_id] for r in rows if r.status == "REVISING" and r.task_id in active]
        waits = dict(self.session.execute(
            select(Execution.order_id, Execution.metrics["revision_wait"]).where(
                Execution.order_id.in_(revising), Execution.parent_execution_id.is_(None),
                Execution.round == 2, Execution.status == "PENDING")
        ).all()) if revising else {}
        tasks = []
        latest = {p.task_id: p for p in self.session.scalars(select(TaskPlan).where(
            TaskPlan.task_id.in_([r.task_id for r in rows])).order_by(TaskPlan.version))}
        for row in rows:
            task = as_dict(row)
            plan = latest.get(row.task_id)
            task['planning_reason'] = (plan.plan_content.get('reason') if row.status == 'DRAFT'
                and plan and plan.task_revision == row.revision else None)
            task["order_id"] = active.get(row.task_id)
            task["current_review_id"] = reviews.get(task["order_id"])
            if wait := waits.get(task["order_id"]):
                task["revision_wait"] = wait
            try:
                task["input_files"] = [
                    files[row.task_id, row.user_id, fid]
                    for fid in task.pop("input_file_ids")
                ]
            except KeyError as exc:
                raise Error(409, "输入文件关联已失效", 7005) from exc
            tasks.append(task)
        return tasks

    def get(self, task_id: str, lock: bool = False) -> Json:
        stmt = select(Task).where(Task.task_id == task_id)
        row = self.session.scalar(stmt.with_for_update() if lock else stmt)
        if row is None:
            raise Error(404, "任务不存在")
        return self._details([row])[0]

    def set_status(self, task_id: str, status: str) -> None:
        self.session.execute(
            update(Task).where(Task.task_id == task_id).values(status=status)
        )

    def page(self, user_id: str, cursor: str | None, limit: int) -> Json:
        stmt = select(Task).where(Task.user_id == user_id)
        if cursor is not None:
            anchor = self.session.scalar(
                select(Task.created_at).where(
                    Task.user_id == user_id, Task.task_id == cursor
                )
            )
            if anchor is None:
                raise Error(422, "无效的任务游标")
            stmt = stmt.where(tuple_(Task.created_at, Task.task_id) < (anchor, cursor))
        rows = list(
            self.session.scalars(
                stmt.order_by(Task.created_at.desc(), Task.task_id.desc()).limit(
                    limit + 1
                )
            )
        )
        return {
            "items": self._details(rows[:limit]),
            "next_cursor": rows[limit - 1].task_id if len(rows) > limit else None,
        }

    def revise(self, task_id: str, description: str, requirements: list[str], file_ids: list[str] | None = None) -> None:
        self.session.execute(
            update(Task)
            .where(Task.task_id == task_id)
            .values(
                revision=Task.revision + 1,
                description=description,
                requirements=requirements,
                status="DRAFT",
                **({'input_file_ids': file_ids} if file_ids is not None else {}),
            )
        )

    def supersede(self, task_id: str) -> None:
        self.session.execute(
            update(TaskPlan)
            .where(
                TaskPlan.task_id == task_id, TaskPlan.status.in_(("DRAFT", "QUOTED"))
            )
            .values(status="SUPERSEDED")
        )

    def has_order_or_pending(self, task_id: str) -> bool:
        orders = select(Order.order_id).where(Order.task_id == task_id)
        active = orders.where(Order.status != "INVALID").exists()
        tx = BlockchainTransaction
        pending = (
            select(tx.id)
            .where(
                tx.status.in_(("PENDING", "UNKNOWN")),
                (tx.business_id == task_id) | tx.business_id.in_(orders),
            )
            .exists()
        )
        return bool(self.session.scalar(select(active | pending)))

    def cancel(self, task_id: str, reason: str) -> None:
        self.session.execute(
            update(Task)
            .where(Task.task_id == task_id)
            .values(status="CANCELLED", cancel_reason=reason)
        )
