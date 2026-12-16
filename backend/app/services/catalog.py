from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.ports import Requests


@dataclass(frozen=True)
class Verification:
    """由 04 对照原请求及签名组织核验后返回。"""

    business_id: str
    operation: str
    request_hash: str
    status: str
    tx_id: str | None = None
    block_number: int | None = None


class Registry(Protocol):
    def submit(
        self, actor: Actor, key: str, operation: str, payload: Json
    ) -> Verification: ...
    def lookup(
        self, actor: Actor, key: str, operation: str, payload: Json, tx_id: str | None
    ) -> Verification: ...


class CatalogStore(Protocol):
    def browse(
        self, capability: str | None, cursor: str | None, limit: int
    ) -> list[Json]: ...
    def find(self, agent_id: str) -> Json | None: ...
    def history(self, agent_id: str) -> Json: ...

    def describe(self, agent_id: str, description: str) -> None: ...

    def start_change(self, intent_id: str, operation: str, payload: Json) -> None: ...
    def change(self, intent_id: str, lock: bool = False) -> Json: ...
    def record(
        self, intent_id: str, status: str, tx_id: str | None, block: int | None
    ) -> None: ...
    def register(self, payload: Json, tx_id: str) -> None: ...
    def price_pending(self, agent_id: str) -> bool: ...
    def price(self, agent_id: str, price: int) -> None: ...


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
    registry: Registry | None = None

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

    def register(
        self,
        actor: Actor,
        key: str,
        *,
        name: str,
        description: str,
        capabilities: list[str],
        service_key: str,
        price: int,
    ) -> Json:
        body = {
            "name": name,
            "description": description,
            "capabilities": capabilities,
            "service_key": service_key,
            "price": price,
        }
        return self._change(actor, key, "RegisterAgent", body)

    def reprice(self, actor: Actor, key: str, agent_id: str, price: int) -> Json:
        return self._change(
            actor, key, "UpdateAgentPrice", {"agent_id": agent_id, "price": price}
        )

    def _change(self, actor: Actor, key: str, operation: str, body: Json) -> Json:
        _provider(actor)
        if type(body["price"]) is not int or not 0 <= body["price"] < 2**53:
            raise Error(422, "价格必须为非负安全整数")
        identity = actor.user_id, operation, key
        command = {**body, "org_id": actor.org_id}
        with self.uow() as u:
            if operation == "UpdateAgentPrice":
                agent_id = body["agent_id"]
                _own(u.catalog, actor, agent_id)
            else:
                agent_id = new_id("AGT")
            saved = u.requests.claim(*identity, digest(command), agent_id)
            if saved is not None and saved["status"] in ("VALID", "INVALID"):
                return saved
            if self.registry is None:
                raise Error(503, "尚未接入服务登记网关", 5001)
            if saved is None:
                if operation == "UpdateAgentPrice" and u.catalog.price_pending(
                    agent_id
                ):
                    raise Error(409, "智能体上一次调价仍在核验中")
                intent_id = new_id("TX")
                payload = {**command, "agent_id": agent_id}
                u.catalog.start_change(intent_id, operation, payload)
                saved_pending = {
                    "agent_id": agent_id,
                    "intent_id": intent_id,
                    "status": "PENDING",
                }
                u.requests.finish(*identity, saved_pending, status="PROCESSING")
            else:
                intent_id = saved["intent_id"]
                previous = u.catalog.change(intent_id)
                payload = previous["payload"]
                if previous["status"] in ("VALID", "INVALID"):
                    return u.requests.replay(*identity, digest(command))

        # 首次才签名；并发、超时与重启后的同键请求只回查。
        try:
            if saved is None:
                result = self.registry.submit(actor, key, operation, payload)
            else:
                result = self.registry.lookup(
                    actor, key, operation, payload, previous["tx_id"]
                )
        except TimeoutError:
            result = Verification(
                payload["agent_id"], operation, digest(payload), "UNKNOWN"
            )

        with self.uow() as u:
            change = u.catalog.change(intent_id, lock=True)
            if change["status"] in ("VALID", "INVALID"):
                return u.requests.replay(*identity, digest(command))
            tx_id = result.tx_id or change["tx_id"]
            final = result.status in ("VALID", "INVALID")
            if (
                result.business_id != change["business_id"]
                or result.operation != operation
                or result.request_hash != change["request_hash"]
                or result.status not in ("VALID", "INVALID", "PENDING", "UNKNOWN")
                or (change["tx_id"] and tx_id != change["tx_id"])
                or (final and not result.tx_id)
            ):
                raise Error(409, "网关结果与服务变更不符", 5002)
            if result.status == "VALID":
                if operation == "UpdateAgentPrice":
                    u.catalog.price(change["business_id"], change["payload"]["price"])
                else:
                    u.catalog.register(change["payload"], tx_id)
            u.catalog.record(intent_id, result.status, tx_id, result.block_number)
            receipt = {
                "agent_id": change["business_id"],
                "intent_id": intent_id,
                "status": result.status,
                "tx_id": tx_id,
            }
            u.requests.finish(
                *identity, receipt, status="COMPLETED" if final else "PROCESSING"
            )
            return receipt
