from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.domain.common import Json
from backend.app.models import IdempotencyRequest, Organization, User


class AccountsRepository:
    def __init__(self, session: Session):
        self.session = session

    def credentials(self, username: str) -> Json | None:
        row = (
            self.session.execute(
                select(User.user_id, User.password_hash)
                .join(Organization)
                .where(
                    User.username == username,
                    User.status == "ACTIVE",
                    Organization.status == "ACTIVE",
                )
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None

    def active(self, user_id: str, session_id: str) -> Json | None:
        row = (
            self.session.execute(
                select(User.user_id, User.org_id, User.role)
                .join(Organization)
                .join(IdempotencyRequest, IdempotencyRequest.actor_id == User.user_id)
                .where(
                    User.user_id == user_id,
                    User.status == "ACTIVE",
                    Organization.status == "ACTIVE",
                    IdempotencyRequest.business_id == session_id,
                    IdempotencyRequest.operation == "login",
                    IdempotencyRequest.status == "COMPLETED",
                )
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None

    def revoke(self, user_id: str, session_id: str) -> None:
        self.session.execute(
            update(IdempotencyRequest)
            .filter_by(actor_id=user_id, operation="login", business_id=session_id)
            .values(status="REVOKED")
        )
