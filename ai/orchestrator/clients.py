import asyncio
import os
from urllib.parse import quote

from ai.orchestrator.protocol import Error
from shared.llm import ModelError, json_request


def segment(value):
    return quote(str(value), safe="")


class Services:
    def __init__(self):
        self.targets = {
            "backend": ("BACKEND_URL", "BACKEND_SERVICE_TOKEN", "http://127.0.0.1:8000"),
            "org2": ("ORG2_AGENTS_URL", "ORG2_SERVICE_TOKEN", "http://127.0.0.1:8102"),
            "org3": ("ORG3_AGENTS_URL", "ORG3_SERVICE_TOKEN", "http://127.0.0.1:8103"),
            "gateway": ("BLOCKCHAIN_GATEWAY_URL", "GATEWAY_SERVICE_TOKEN", "http://127.0.0.1:3000"),
        }

    async def call(self, service, method, path, body=None, key=None):
        url_var, token_var, default = self.targets[service]
        token = os.getenv(token_var, "")
        aliases = {"backend": "EVENT_TOKEN", "org2": "ORG2_CALLER_TOKEN", "gateway": "BLOCKCHAIN_GATEWAY_TOKEN"}
        token = token or os.getenv(aliases.get(service, ""), "")
        if not token:
            raise Error(503, f"未配置 {token_var}")
        base = os.getenv(url_var, default).rstrip("/")
        try:
            response = await asyncio.to_thread(json_request, base + "/api/v1" + path,
                                             token=token, method=method, body=body, key=key)
        except ModelError as exc:
            status = exc.http_status if exc.http_status in (400, 401, 403, 404, 409, 422, 429) else 503
            raise Error(status, f"{service}: {exc}") from None
        if (not isinstance(response, dict) or type(response.get("code")) is not int
                or response["code"] != 0 or not isinstance(response.get("data"), dict)):
            raise Error(503, f"{service}: 不符合统一响应协议")
        return response["data"]

    async def agents(self, service):
        result, cursor, seen = [], None, set()
        for _ in range(10):
            path = "/agents?limit=100" + ("&cursor=" + segment(cursor) if cursor else "")
            page = await self.call(service, "GET", path)
            if not isinstance(page, dict) or not isinstance(page.get("items"), list):
                raise Error(503, "服务目录必须返回 items 和 next_cursor")
            result.extend(page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                return result
            if cursor in seen:
                break
            seen.add(cursor)
        raise Error(503, "服务目录分页过多或游标重复")

    async def valid_tx(self, tx_id):
        tx = await self.call("gateway", "GET", "/transactions/" + segment(tx_id))
        return tx.get("tx_id") == tx_id and tx.get("validation_status") == "VALID"

    async def order(self, order_id):
        order = await self.call("gateway", "GET", "/orders/" + segment(order_id))
        if order.get("order_id") != order_id:
            raise Error(503, "网关返回了不同订单")
        return order
