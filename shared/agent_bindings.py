"""组织服务按 service_key 自动加载平台已确认的智能体目录。"""
import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager

from shared.llm import ModelError, json_request

log = logging.getLogger("trustagent.bindings")
REFRESH_SECONDS = 5


class BindingError(Exception):
    pass


def load_bindings(org_id, definitions):
    token_name = {"ORG-002": "ORG2_CALLER_TOKEN", "ORG-003": "ORG3_AGENTS_TOKEN"}[org_id]
    token = os.getenv(token_name, "")
    if not token:
        raise BindingError("未配置组织服务的目录查询凭证")
    try:
        response = json_request(os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
                                + "/api/v1/internal/agent-bindings", token=token, timeout=5)
    except ModelError:
        raise BindingError("平台登记目录暂不可用") from None
    if not isinstance(response, dict) or response.get("code") != 0:
        raise BindingError("平台登记目录响应无效")
    data = response.get("data")
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise BindingError("平台登记目录缺少条目")
    result, keys = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get("org_id") != org_id:
            raise BindingError("目录包含其他组织或无效条目")
        key = row.get("service_key")
        if not isinstance(key, str) or key in keys:
            raise BindingError("目录服务标识重复或无效")
        keys.add(key)
        if key not in definitions:
            continue
        template = definitions[key]
        aid, price = row.get("agent_id"), row.get("price")
        if (not isinstance(aid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", aid)
                or aid in result or row.get("capabilities") != template["capabilities"]
                or type(price) is not int or not 0 <= price < 2**53 or not row.get("registration_tx_id")
                or not isinstance(row.get("name"), str) or not row["name"]):
            raise BindingError("登记编号、能力或报价与服务不符")
        result[aid] = dict(template, agent_id=aid, org_id=org_id, service_key=key,
                           name=row["name"], price=price)
    return result


@asynccontextmanager
async def auto_bindings(service):
    """测试可注入固定目录。正式服务在启动和每五秒自动刷新。"""
    if getattr(service, "binding_org", None) is None:
        yield
        return

    async def refresh():
        try:
            agents = await asyncio.to_thread(load_bindings, service.binding_org, service.binding_definitions)
            service.agents = agents
            service.bindings_ready = True
        except BindingError as exc:
            service.bindings_ready = False
            log.warning("%s 等待自动接入 %s", service.binding_org, exc)

    async def poll():
        while True:
            await asyncio.sleep(REFRESH_SECONDS)
            await refresh()

    await refresh()
    task = asyncio.create_task(poll())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
