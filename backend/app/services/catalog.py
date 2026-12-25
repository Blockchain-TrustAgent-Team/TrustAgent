from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.audit import audit
from backend.app.services.decorators import Scope, idempotent, transactional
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


@dataclass(frozen=True)
class PendingChange:
    payload: Json
    dispatch: bool
    tx_id: str | None = None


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
    def check_service_key(self, org_id: str, service_key: str) -> None: ...
    def price_pending(self, agent_id: str) -> bool: ...
    def price(self, agent_id: str, price: int) -> None: ...
    def check_retirement(self, agent_id: str) -> None: ...
    def retire(self, agent_id: str) -> None: ...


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

    @transactional
    def browse(
        self, u: CatalogUnit, capability: str | None, cursor: str | None, limit: int
    ) -> Json:
        rows = u.catalog.browse(capability, cursor, limit + 1)
        return {
            "items": rows[:limit],
            "next_cursor": rows[limit - 1]["agent_id"]
            if len(rows) > limit
            else None,
        }

    @transactional
    def detail(self, u: CatalogUnit, agent_id: str) -> Json:
        return _find(u.catalog, agent_id)

    @transactional
    def history(self, u: CatalogUnit, agent_id: str) -> Json:
        _find(u.catalog, agent_id)
        return {"agent_id": agent_id, **u.catalog.history(agent_id)}

    @audit("DescribeAgent")
    @transactional
    def describe(
        self, u: CatalogUnit, actor: Actor, key: str, agent_id: str, description: str
    ) -> Json:
        _provider(actor)
        scope = Scope(actor.user_id, "DescribeAgent", key)
        fingerprint = digest({"agent_id": agent_id, "description": description})
        _own(u.catalog, actor, agent_id)

        @idempotent(u.requests, scope, fingerprint, agent_id)
        def update_description() -> Json:
            u.catalog.describe(agent_id, description)
            return _find(u.catalog, agent_id)

        return update_description()

    @audit("RegisterAgent")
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

    @audit("UpdateAgentPrice")
    def reprice(self, actor: Actor, key: str, agent_id: str, price: int) -> Json:
        return self._change(
            actor, key, "UpdateAgentPrice", {"agent_id": agent_id, "price": price}
        )

    @audit("RetireAgent")
    def retire(self, actor: Actor, key: str, agent_id: str) -> Json:
        return self._change(actor, key, "RetireAgent", {"agent_id": agent_id})

    def _change(self, actor: Actor, key: str, operation: str, body: Json) -> Json:
        _provider(actor)
        if operation != "RetireAgent" and (type(body["price"]) is not int or not 0 <= body["price"] < 2**53):
            raise Error(422, "价格必须为非负安全整数")
        scope = Scope(actor.user_id, operation, key)
        command = {**body, "org_id": actor.org_id}
        fingerprint = digest(command)
        receipt, pending = self._prepare(actor, scope, command, fingerprint)
        if pending is None:
            return receipt

        # 已提交本地意图并释放事务。超时、并发及重启后同键请求只回查。
        payload = pending.payload
        try:
            if pending.dispatch:
                result = self.registry.submit(actor, key, operation, payload)
            else:
                result = self.registry.lookup(
                    actor, key, operation, payload, pending.tx_id
                )
        except TimeoutError:
            result = Verification(
                payload["agent_id"], operation, digest(payload), "UNKNOWN"
            )
        return self._record(scope, fingerprint, receipt["intent_id"], result)

    @transactional
    def _prepare(
        self,
        u: CatalogUnit,
        actor: Actor,
        scope: Scope,
        command: Json,
        fingerprint: str,
    ) -> tuple[Json, PendingChange | None]:
        reprice = scope.operation != "RegisterAgent"
        if reprice:
            agent_id = command["agent_id"]
            _own(u.catalog, actor, agent_id)
        else:
            agent_id = new_id("AGT")
        pending = None

        @idempotent(u.requests, scope, fingerprint, agent_id, status="PROCESSING")
        def reserve() -> Json:
            nonlocal pending
            if self.registry is None:
                raise Error(503, "尚未接入服务登记网关", 5001)
            if not reprice:
                u.catalog.check_service_key(actor.org_id, command["service_key"])
            if reprice and u.catalog.price_pending(agent_id):
                raise Error(409, "智能体有服务变更仍在核验中")
            if reprice:
                if _find(u.catalog, agent_id)["status"] == "RETIRED":
                    raise Error(409, "智能体已下架，请重新注册服务")
                if scope.operation == "RetireAgent":
                    u.catalog.check_retirement(agent_id)
            intent_id = new_id("TX")
            payload = {**command, "agent_id": agent_id}
            u.catalog.start_change(intent_id, scope.operation, payload)
            pending = PendingChange(payload, dispatch=True)
            return {"agent_id": agent_id, "intent_id": intent_id, "status": "PENDING"}

        saved = reserve()
        if pending is not None or saved["status"] in ("VALID", "INVALID", "REJECTED"):
            return saved, pending
        if self.registry is None:
            raise Error(503, "尚未接入服务登记网关", 5001)
        previous = u.catalog.change(saved["intent_id"])
        if previous["status"] in ("VALID", "INVALID"):
            return u.requests.replay(*scope, fingerprint), None
        return saved, PendingChange(previous["payload"], False, previous["tx_id"])

    @transactional
    def _record(
        self,
        u: CatalogUnit,
        scope: Scope,
        fingerprint: str,
        intent_id: str,
        result: Verification,
    ) -> Json:
        operation = scope.operation
        change = u.catalog.change(intent_id, lock=True)
        if change["status"] in ("VALID", "INVALID"):
            return u.requests.replay(*scope, fingerprint)
        tx_id = result.tx_id or change["tx_id"]
        final = result.status in ("VALID", "INVALID", "REJECTED")
        if (
            result.business_id != change["business_id"]
            or result.operation != operation
            or result.request_hash != change["request_hash"]
            or result.status not in ("VALID", "INVALID", "PENDING", "UNKNOWN", "REJECTED")
            or (change["tx_id"] and tx_id != change["tx_id"])
            or (result.status in ("VALID", "INVALID") and not result.tx_id)
            or (result.status == "REJECTED" and (operation != "RetireAgent" or result.tx_id or change["tx_id"]))
        ):
            raise Error(409, "网关结果与服务变更不符", 5002)
        if result.status == "VALID":
            if operation == "RetireAgent":
                u.catalog.retire(change["business_id"])
            elif operation == "UpdateAgentPrice":
                u.catalog.price(change["business_id"], change["payload"]["price"])
            else:
                u.catalog.register(change["payload"], tx_id)
        u.catalog.record(intent_id, "INVALID" if result.status == "REJECTED" else result.status, tx_id, result.block_number)
        receipt = {
            "agent_id": change["business_id"],
            "intent_id": intent_id,
            "status": result.status,
            "tx_id": tx_id,
        }
        u.requests.finish(
            *scope, receipt, status="COMPLETED" if final else "PROCESSING"
        )
        return receipt
