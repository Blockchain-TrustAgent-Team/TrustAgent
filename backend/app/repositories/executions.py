"""执行仓储。调用方先锁任务，再读取订单、根执行和子执行。"""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json
from backend.app.models import Execution, Review, Subtask
from backend.app.repositories.common import as_dict


class ExecutionsRepository:
    def __init__(self, session: Session):
        self.session = session

    def order_id(self, execution_id: str) -> str:
        order_id = self.session.scalar(
            select(Execution.order_id).filter_by(execution_id=execution_id)
        )
        if not order_id:
            raise Error(404, "执行不存在")
        return order_id

    def root(self, order_id: str, number: int) -> Json | None:
        row = self.session.scalar(
            select(Execution).filter_by(
                order_id=order_id, round=number, parent_execution_id=None
            )
        )
        return as_dict(row) if row else None

    def review(self, review_id: str) -> Json | None:
        row = self.session.get(Review, review_id)
        return as_dict(row) if row else None

    def reset(self, plan_id: str, subtask_ids: set[str]) -> None:
        self.session.execute(
            update(Subtask)
            .where(Subtask.plan_id == plan_id, Subtask.subtask_id.in_(subtask_ids))
            .values(status="PENDING")
        )

    def add(self, **fields) -> None:
        self.session.add(Execution(**fields))
        self.session.flush()

    def get(self, execution_id: str) -> Json | None:
        row = self.session.get(Execution, execution_id)
        return as_dict(row) if row else None

    def change(self, execution_id: str, **fields) -> None:
        self.session.execute(
            update(Execution).filter_by(execution_id=execution_id).values(**fields)
        )
