from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest
from backend.app.services.ports import Requests


class CatalogStore(Protocol):
    def browse(
        self, capability: str | None, cursor: str | None, limit: int
    ) -> list[Json]: ...
    def find(self, agent_id: str) -> Json | None: ...
    def history(self, agent_id: str) -> Json: ...

    def describe(self, agent_id: str, description: str) -> None: ...


class CatalogUnit(Protocol):
    requests: Requests
    catalog: CatalogStore


def _find(store: CatalogStore, agent_id: str) -> Json:
    agent = store.find(agent_id)
    if not agent:
        raise Error(404, "智能体不存在")
    return agent


def _provider(actor: Actor) -> None:
    actor.require("PROVIDER")
    if actor.org_id not in {"ORG-002", "ORG-003"}:
        raise Error(403, "组织无服务维护权限", 1003)


def _own(store: CatalogStore, actor: Actor, agent_id: str) -> None:
    if _find(store, agent_id)["org_id"] != actor.org_id:
        raise Error(403, "无权维护其他组织的智能体", 1003)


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

    def describe(self, actor: Actor, key: str, agent_id: str, description: str) -> Json:
        _provider(actor)
        identity = actor.user_id, "DescribeAgent", key
        fingerprint = digest({"agent_id": agent_id, "description": description})
        with self.uow() as u:
            _own(u.catalog, actor, agent_id)
            replay = u.requests.claim(*identity, fingerprint, agent_id)
            if replay is not None:
                return replay
            u.catalog.describe(agent_id, description)
            agent = _find(u.catalog, agent_id)
            u.requests.finish(*identity, agent)
            return agent
