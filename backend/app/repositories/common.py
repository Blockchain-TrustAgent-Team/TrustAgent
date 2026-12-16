from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.core.database import Base
from backend.app.domain.common import Error, Json, new_id
from backend.app.models import IdempotencyRequest as Entry


def as_dict(row: Base) -> Json:
    data = {}
    for column in row.__table__.columns:
        value = getattr(row, column.key)
        data[column.key] = (
            value.astimezone(UTC).isoformat() if isinstance(value, datetime) else value
        )
    return data


def _scope(actor_id: str, operation: str, key: str) -> Json:
    return {"actor_id": actor_id, "operation": operation, "idempotency_key": key}


class RequestRepository:
    def __init__(self, session: Session):
        self.session = session

    def replay(
        self, actor_id: str, operation: str, key: str, request_hash: str
    ) -> Json | None:
        entry = self.session.scalar(
            select(Entry).filter_by(**_scope(actor_id, operation, key))
        )
        if entry is None:
            return None
        if entry.request_hash != request_hash:
            raise Error(409, "幂等键已用于其他参数")
        if entry.status == "REVOKED":
            raise Error(401, "会话已退出，请重新登录", 1001)
        if entry.response is None:
            raise Error(409, "请求未完成")
        return entry.response

    def claim(
        self,
        actor_id: str,
        operation: str,
        key: str,
        request_hash: str,
        business_id: str,
    ) -> Json | None:
        # READ COMMITTED 下唯一键冲突会先等竞争事务完成，再以新语句读取其结果。
        scope = _scope(actor_id, operation, key)
        stmt = insert(Entry).values(
            id=new_id("IDM"),
            **scope,
            business_id=business_id,
            status="PROCESSING",
            request_hash=request_hash,
        )
        inserted = self.session.scalar(
            stmt.on_conflict_do_nothing(index_elements=list(scope)).returning(Entry.id)
        )
        if inserted is None:
            return self.replay(actor_id, operation, key, request_hash)
        return None

    def finish(
        self,
        actor_id: str,
        operation: str,
        key: str,
        response: Json,
        status: str = "COMPLETED",
    ) -> None:
        self.session.execute(
            update(Entry)
            .filter_by(**_scope(actor_id, operation, key))
            .values(status=status, response=response)
        )
