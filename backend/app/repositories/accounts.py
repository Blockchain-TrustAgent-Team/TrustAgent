from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.common import Json
from backend.app.models import Organization, User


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
