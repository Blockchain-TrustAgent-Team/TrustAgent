from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.common import Json
from backend.app.models import Agent, Organization


class CatalogRepository:
    def __init__(self, session: Session):
        self.session = session

    def _agents(self):
        return (
            select(
                Agent.agent_id,
                Agent.org_id,
                Organization.msp_id.label("owner_msp"),
                Agent.name,
                Agent.description,
                Agent.capabilities,
                Agent.service_key,
                Agent.price,
                Agent.status,
            )
            .join(Organization, Organization.org_id == Agent.org_id)
            .where(Organization.status == "ACTIVE")
        )

    def browse(
        self, capability: str | None, cursor: str | None, limit: int
    ) -> list[Json]:
        query = self._agents()
        if capability is not None:
            query = query.where(Agent.capabilities.contains([capability]))
        if cursor:
            query = query.where(Agent.agent_id > cursor)
        rows = self.session.execute(
            query.order_by(Agent.agent_id).limit(limit)
        ).mappings()
        return [dict(row) for row in rows]

    def find(self, agent_id: str) -> Json | None:
        query = self._agents().where(Agent.agent_id == agent_id)
        row = self.session.execute(query).mappings().one_or_none()
        return dict(row) if row else None
