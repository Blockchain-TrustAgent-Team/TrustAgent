from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from backend.app.domain.common import Error, Json


class CatalogStore(Protocol):
    def browse(
        self, capability: str | None, cursor: str | None, limit: int
    ) -> list[Json]: ...
    def find(self, agent_id: str) -> Json | None: ...
    def history(self, agent_id: str) -> Json: ...


class CatalogUnit(Protocol):
    catalog: CatalogStore


def _find(store: CatalogStore, agent_id: str) -> Json:
    agent = store.find(agent_id)
    if not agent:
        raise Error(404, "智能体不存在")
    return agent


@dataclass
class Catalog:
    uow: Callable[[], AbstractContextManager[CatalogUnit]]

    def browse(self, capability: str | None, cursor: str | None, limit: int) -> Json:
        with self.uow() as u:
            rows = u.catalog.browse(capability, cursor, limit + 1)
            return {
                "items": rows[:limit],
                "next_cursor": rows[limit - 1]["agent_id"]
                if len(rows) > limit
                else None,
            }

    def detail(self, agent_id: str) -> Json:
        with self.uow() as u:
            return _find(u.catalog, agent_id)

    def history(self, agent_id: str) -> Json:
        with self.uow() as u:
            _find(u.catalog, agent_id)
            return {"agent_id": agent_id, **u.catalog.history(agent_id)}
