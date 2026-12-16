from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.common import Json
from backend.app.models import Organization


class OrganizationsRepository:
    def __init__(self, session: Session):
        self.session = session

    def _visible(self):
        return select(
            Organization.org_id,
            Organization.name,
            Organization.org_type,
            Organization.msp_id,
            Organization.description,
            Organization.status,
        ).where(Organization.status == "ACTIVE")

    def browse(self, cursor: str | None, limit: int) -> list[Json]:
        query = self._visible()
        if cursor:
            query = query.where(Organization.org_id > cursor)
        rows = self.session.execute(query.order_by(Organization.org_id).limit(limit))
        return [dict(row) for row in rows.mappings()]

    def find(self, org_id: str) -> Json | None:
        query = self._visible().where(Organization.org_id == org_id)
        row = self.session.execute(query).mappings().one_or_none()
        return dict(row) if row else None
