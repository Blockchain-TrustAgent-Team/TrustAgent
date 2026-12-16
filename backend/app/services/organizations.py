from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from backend.app.domain.common import Error, Json
from backend.app.services.decorators import transactional


class OrganizationsStore(Protocol):
    def browse(self, cursor: str | None, limit: int) -> list[Json]: ...
    def find(self, org_id: str) -> Json | None: ...


class OrganizationsUnit(Protocol):
    organizations: OrganizationsStore


@dataclass
class Organizations:
    uow: Callable[[], AbstractContextManager[OrganizationsUnit]]

    @transactional
    def browse(self, u: OrganizationsUnit, cursor: str | None, limit: int) -> Json:
        rows = u.organizations.browse(cursor, limit + 1)
        return {
            "items": rows[:limit],
            "next_cursor": rows[limit - 1]["org_id"] if len(rows) > limit else None,
        }

    @transactional
    def detail(self, u: OrganizationsUnit, org_id: str) -> Json:
        org = u.organizations.find(org_id)
        if not org:
            raise Error(404, "组织不存在", 1004)
        return org
