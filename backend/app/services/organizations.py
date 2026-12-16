from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from backend.app.domain.common import Error, Json


class OrganizationsStore(Protocol):
    def browse(self, cursor: str | None, limit: int) -> list[Json]: ...
    def find(self, org_id: str) -> Json | None: ...


class OrganizationsUnit(Protocol):
    organizations: OrganizationsStore


@dataclass
class Organizations:
    uow: Callable[[], AbstractContextManager[OrganizationsUnit]]

    def browse(self, cursor: str | None, limit: int) -> Json:
        with self.uow() as u:
            rows = u.organizations.browse(cursor, limit + 1)
            return {
                "items": rows[:limit],
                "next_cursor": rows[limit - 1]["org_id"] if len(rows) > limit else None,
            }

    def detail(self, org_id: str) -> Json:
        with self.uow() as u:
            org = u.organizations.find(org_id)
            if not org:
                raise Error(404, "组织不存在", 1004)
            return org
