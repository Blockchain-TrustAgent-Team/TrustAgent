from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json
from backend.app.models import Agent, Organization, Subtask, TaskPlan
from backend.app.repositories.common import as_dict


class PlansRepository:
    def __init__(self, session: Session):
        self.session = session

    def latest(self, task_id: str) -> Json | None:
        rows = self.page(task_id, None, 1)
        return rows[0] if rows else None

    def page(self, task_id: str, before: int | None, limit: int) -> list[Json]:
        stmt = select(TaskPlan).where(TaskPlan.task_id == task_id)
        if before is not None:
            stmt = stmt.where(TaskPlan.version < before)
        rows = self.session.scalars(stmt.order_by(TaskPlan.version.desc()).limit(limit))
        return [as_dict(row) for row in rows]

    def statuses(self, plan_id: str) -> dict[str, str]:
        return dict(
            self.session.execute(
                select(Subtask.subtask_id, Subtask.status).where(
                    Subtask.plan_id == plan_id
                )
            ).all()
        )

    def start(self, draft: Json) -> None:
        self.session.add(TaskPlan(**draft))

    def agents(self, ids: set[str]) -> dict[str, Json]:
        rows = self.session.scalars(
            select(Agent)
            .join(Organization)
            .where(Agent.agent_id.in_(ids), Organization.status == "ACTIVE")
            .order_by(Agent.agent_id)
            .with_for_update(read=True)
        )
        return {row.agent_id: as_dict(row) for row in rows}

    def complete(self, plan_id: str, fields: Json) -> None:
        self.session.execute(
            update(TaskPlan).where(TaskPlan.plan_id == plan_id).values(**fields)
        )
        rows = [
            {
                **{
                    key: p[key]
                    for key in (
                        "subtask_id",
                        "agent_id",
                        "name",
                        "description",
                        "capability",
                        "dependencies",
                        "reason",
                    )
                },
                "plan_id": plan_id,
                "quoted_price": p["price"] if p["accepted"] else None,
                "status": "ACCEPTED" if p["accepted"] else "REJECTED",
            }
            for p in fields["plan_content"]["subtasks"]
        ]
        if not rows:
            return
        added = self.session.scalars(
            insert(Subtask)
            .values(rows)
            .on_conflict_do_nothing()
            .returning(Subtask.subtask_id)
        ).all()
        if len(added) != len(rows):
            raise Error(409, "子任务编号已被使用")
