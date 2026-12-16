from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.common import Json
from backend.app.models import TaskPlan
from backend.app.repositories.common import as_dict


class PlansRepository:
    def __init__(self, session: Session):
        self.session = session

    def latest(self, task_id: str) -> Json | None:
        row = self.session.scalar(
            select(TaskPlan)
            .where(TaskPlan.task_id == task_id)
            .order_by(TaskPlan.version.desc())
            .limit(1)
        )
        return as_dict(row) if row else None

    def start(self, draft: Json) -> None:
        self.session.add(TaskPlan(**draft))
