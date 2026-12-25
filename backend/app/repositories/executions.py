"""执行仓储。调用方先锁任务，再读取订单、根执行和子执行。"""

from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Error, Json, digest, new_id
from backend.app.models import (
    Artifact,
    BlockchainTransaction,
    Execution,
    ExecutionLog,
    Review,
    Subtask,
    Task,
)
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

    def lock_task(self, task_id: str) -> Json:
        task = self.session.get(Task, task_id, with_for_update=True)
        if not task:
            raise Error(404, "任务不存在")
        return as_dict(task)

    def log(self, event_id: str) -> Json | None:
        row = self.session.get(ExecutionLog, event_id)
        return as_dict(row) if row else None

    def completion_log(self, execution_id: str) -> Json | None:
        return self.terminal_log(execution_id, "AGENT_COMPLETED")

    def terminal_log(self, execution_id: str, kind: str) -> Json | None:
        row = self.session.scalar(select(ExecutionLog).where(
            ExecutionLog.execution_id == execution_id, ExecutionLog.event_type == kind
        ).order_by(ExecutionLog.seq.desc()).limit(1))
        return as_dict(row) if row else None

    def append_log(
        self,
        task_id: str,
        event_type: str,
        payload: Json,
        *,
        execution_id: str | None = None,
        event_id: str | None = None,
        at: datetime | None = None,
    ) -> Json:
        """调用方已锁定任务。在当前事务内分配序号，供补查与推送共用。"""
        if event_id is not None:
            existing = self.session.get(ExecutionLog, event_id)
            if existing:
                if (
                    existing.task_id != task_id
                    or existing.execution_id != execution_id
                    or existing.event_type != event_type
                    or digest(existing.payload) != digest(payload)
                    or (at is not None and existing.occurred_at != at)
                ):
                    raise Error(409, "事件编号已用于不同内容", 3002)
                return {"event_id": event_id, "seq": existing.seq}
        seq = self.session.scalar(
            select(func.coalesce(func.max(ExecutionLog.seq), 0) + 1).where(
                ExecutionLog.task_id == task_id
            )
        )
        row = ExecutionLog(
            task_id=task_id,
            event_id=event_id or new_id("EVT"),
            execution_id=execution_id,
            seq=seq,
            event_type=event_type,
            occurred_at=at or datetime.now(UTC),
            message=event_type,
            payload=payload,
        )
        self.session.add(row)
        self.session.flush()
        return {"event_id": row.event_id, "seq": seq}

    def subtask(self, subtask_id: str) -> Json | None:
        row = self.session.get(Subtask, subtask_id)
        return as_dict(row) if row else None

    def set_subtask(self, subtask_id: str, status: str) -> None:
        self.session.execute(
            update(Subtask).filter_by(subtask_id=subtask_id).values(status=status)
        )

    def first_attempt(self, root_id: str, subtask_id: str) -> Json | None:
        row = self.session.scalar(
            select(Execution).filter_by(
                parent_execution_id=root_id, subtask_id=subtask_id, attempt=1
            )
        )
        return as_dict(row) if row else None

    def dependency_files(
        self, order_id: str, number: int, subtask_id: str
    ) -> list[str]:
        producer = self.session.scalar(
            select(Execution)
            .where(
                Execution.order_id == order_id,
                Execution.subtask_id == subtask_id,
                Execution.round <= number,
            )
            .order_by(Execution.round.desc(), Execution.attempt.desc())
            .limit(1)
        )
        if not producer or producer.status != "COMPLETED":
            return []
        return list(
            self.session.scalars(
                select(Artifact.file_id)
                .filter_by(execution_id=producer.execution_id)
                .order_by(Artifact.kind)
            )
        )

    def report_change_log(self, order_id: str, number: int, plan_id: str) -> str | None:
        cleaner = self.session.scalar(
            select(Subtask).filter_by(plan_id=plan_id, capability="data_cleaning")
        )
        if cleaner is None:
            return None
        if cleaner.status != "COMPLETED":
            raise Error(409, "清洗尚未完成", 3002)
        file_id = self.session.scalar(
            select(Artifact.file_id)
            .join(Execution, Execution.execution_id == Artifact.execution_id)
            .where(
                Execution.order_id == order_id,
                Execution.subtask_id == cleaner.subtask_id,
                Execution.status == "COMPLETED",
                Execution.round <= number,
                Artifact.kind == "change_log",
            )
            .order_by(Execution.round.desc(), Execution.attempt.desc(), Artifact.version.desc())
            .limit(1)
        )
        if not file_id:
            raise Error(409, "缺少清洗变更记录", 3002)
        return file_id

    def artifact_kinds(self, execution_id: str) -> set[str]:
        return set(
            self.session.scalars(
                select(Artifact.kind).filter_by(execution_id=execution_id)
            )
        )

    def verified_failure(self, execution_id: str, tx_id: str) -> bool:
        return (
            self.session.scalar(
                select(BlockchainTransaction.id).filter_by(
                    business_id=execution_id,
                    tx_type="RecordFailure",
                    tx_id=tx_id,
                    status="VALID",
                )
            )
            is not None
        )

    def details(self, execution_id: str) -> list[Json]:
        query = (
            select(Execution)
            .where(
                (Execution.execution_id == execution_id)
                | (Execution.parent_execution_id == execution_id)
            )
            .order_by(Execution.started_at, Execution.execution_id)
        )
        return [as_dict(row) for row in self.session.scalars(query)]

    def logs(self, task_id: str, after_seq: int, limit: int) -> list[Json]:
        query = (
            select(ExecutionLog)
            .where(ExecutionLog.task_id == task_id, ExecutionLog.seq > after_seq)
            .order_by(ExecutionLog.seq)
            .limit(limit)
        )
        return [as_dict(row) for row in self.session.scalars(query)]
