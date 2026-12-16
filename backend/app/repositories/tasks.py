from sqlalchemy import select, tuple_, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json
from backend.app.models import BlockchainTransaction, File, Order, Task, TaskPlan
from backend.app.repositories.common import as_dict


class TasksRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, fields: Json) -> None:
        self.session.add(Task(**fields))
        self.session.flush()

    def bind_inputs(self, task_id: str, owner_id: str, file_ids: list[str]) -> None:
        """与 04 共用文件元数据，按固定顺序加锁，输出仍按提交顺序。"""
        stmt = (
            select(File)
            .where(File.file_id.in_(file_ids))
            .order_by(File.file_id)
            .with_for_update()
        )
        files = self.session.scalars(stmt).all()
        if len(files) != len(file_ids):
            raise Error(404, "输入文件不存在", 7002)
        for file in files:
            if file.owner_id != owner_id:
                raise Error(403, "无权使用此文件", 7003)
            if file.task_id is not None:
                raise Error(409, "输入文件已关联任务", 7004)
            file.task_id = task_id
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
        tasks = []
        for row in rows:
            task = as_dict(row)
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

    def revise(self, task_id: str, description: str, requirements: list[str]) -> None:
        self.session.execute(
            update(Task)
            .where(Task.task_id == task_id)
            .values(
                revision=Task.revision + 1,
                description=description,
                requirements=requirements,
                status="DRAFT",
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
