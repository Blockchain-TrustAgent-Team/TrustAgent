from typing import Protocol

from backend.app.domain.common import Json


class Requests(Protocol):
    def replay(
        self, actor_id: str, operation: str, key: str, request_hash: str
    ) -> Json | None: ...
    def claim(
        self,
        actor_id: str,
        operation: str,
        key: str,
        request_hash: str,
        business_id: str,
    ) -> Json | None: ...
    def finish(
        self,
        actor_id: str,
        operation: str,
        key: str,
        response: Json,
        status: str = "COMPLETED",
    ) -> None: ...
