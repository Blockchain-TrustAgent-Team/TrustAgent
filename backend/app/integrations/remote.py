"""出站请求只访问配置的服务。超时只表示未确认，写操作不自动重发。"""
import http.client
import json
import os
import re
from urllib.parse import urlsplit

from backend.app.domain.common import Error, digest, new_id
from backend.app.integrations.access import secret
from backend.app.services.audit import request_id
from backend.app.services.catalog import Verification

ORGS = {"ORG-002": "ORG2_AGENTS", "ORG-003": "ORG3_AGENTS"}
GATEWAY = "BLOCKCHAIN_GATEWAY"
MAX_RESPONSE = 4 * 1024**2


def _invalid_number(value):
    raise ValueError("非有限数值")


def segment(value):
    if not isinstance(value, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", value):
        raise Error(422, "服务资源编号无效", 9002)
    return value


def credential(user_id):
    try:
        token = json.loads(os.getenv("GATEWAY_USER_TOKENS") or "{}")[user_id]
        if (isinstance(token, str) and len(token) >= 32 and token.isascii()
                and token.isprintable() and token != os.getenv("BLOCKCHAIN_GATEWAY_TOKEN")):
            return token
    except (KeyError, ValueError, TypeError):
        pass
    raise Error(503, "尚未配置对应用户的独立网关凭证", 5001)


def service_url(service):
    try:
        url = urlsplit(os.getenv(service + "_URL", ""))
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or url.query or url.fragment or url.port == 0):
            raise ValueError
        return url
    except ValueError as exc:
        raise Error(503, f"请配置 {service}_URL", 9001) from exc


def call(service, path, *, body=None, key=None, method=None, user=None, trace=None):
    url = service_url(service)
    token = credential(user) if user else secret(service + "_TOKEN")
    rid = request_id()
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json",
               "X-Request-ID": trace or (rid if rid != "-" else new_id("REQ"))}
    data = None
    if body is not None:
        if not key or not key.isascii() or not key.isprintable():
            raise Error(422, "请求缺少有效幂等键", 9002)
        headers.update({"Idempotency-Key": key, "Content-Type": "application/json"})
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    client = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = client(url.hostname, url.port, timeout=10)
    try:
        conn.request(method or ("POST" if data is not None else "GET"),
                     url.path.rstrip("/") + "/api/v1" + path, data, headers)
        response = conn.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        if response.status not in (200, 201, 202):
            status = response.status if response.status in (404, 409, 422) else 503
            raise Error(status, f"{service} 返回 HTTP {response.status}", 5001 if service == GATEWAY else 3003)
        if len(raw) > MAX_RESPONSE:
            raise ValueError
        obj = json.loads(raw, parse_constant=_invalid_number)
        if isinstance(obj, dict) and "code" in obj:
            if obj["code"] != 0:
                raise ValueError
            obj = obj["data"]
        if not isinstance(obj, dict):
            raise ValueError
        return obj
    except (OSError, http.client.HTTPException, ValueError, KeyError, RecursionError) as exc:
        raise Error(503, f"{service} 响应待核验", 5001 if service == GATEWAY else 3003) from exc
    finally:
        conn.close()


def agent_state(org_id, agent_id):
    if org_id not in ORGS:
        raise Error(422, "未知服务组织", 3002)
    row = call(ORGS[org_id], "/agents/" + segment(agent_id))
    if (row.get("agent_id") != agent_id or row.get("org_id") != org_id
            or row.get("status") not in ("AVAILABLE", "BUSY", "OFFLINE")):
        raise Error(409, "服务身份或状态不匹配", 3002)
    return row


class AvailabilityAdapter:
    def verify(self, items):
        for line in items:
            agent = agent_state(line["org_id"], line["agent_id"])
            if (agent["status"] != "AVAILABLE" or type(agent.get("price")) is not int
                    or agent["price"] != line["price"] or not isinstance(agent.get("capabilities"), list)
                    or line["capability"] not in agent["capabilities"]):
                return False
        return True


def transaction_status(tx_id):
    data = call(GATEWAY, "/transactions/" + segment(tx_id))
    if data.get("tx_id") != tx_id or data.get("validation_status") not in (
            "PENDING", "UNKNOWN", "INVALID", "VALID"):
        raise Error(409, "交易回查结果不符", 5002)
    return data


def verify_tx(tx_id):
    tx = transaction_status(tx_id)
    if tx["validation_status"] != "VALID":
        raise Error(409, "交易未确认有效", 5002)
    return tx


class RegistryAdapter:
    def submit(self, actor, key, operation, payload):
        register = operation == "RegisterAgent"
        path = "/agents" if register else "/agents/" + segment(payload["agent_id"]) + "/price"
        body = {k: v for k, v in payload.items() if k != "org_id"} if register else {"price": payload["price"]}
        try:
            result = call(GATEWAY, path, body=body, method="POST" if register else "PATCH",
                          key=key, user=actor.user_id)
        except Error as exc:
            if exc.status != 503:
                raise
            return Verification(payload["agent_id"], operation, digest(payload), "UNKNOWN")
        if result.get("business_id") != payload["agent_id"]:
            raise Error(409, "登记交易与目标不符", 5002)
        return self.lookup(actor, key, operation, payload, result.get("tx_id"))

    def lookup(self, actor, key, operation, payload, tx_id):
        aid = payload["agent_id"]
        def result(status, block=None):
            return Verification(aid, operation, digest(payload), status, tx_id, block)
        try:
            if not tx_id:
                agent = call(GATEWAY, "/agents/" + segment(aid))
                tx_id = agent.get("registration_tx_id" if operation == "RegisterAgent" else "price_tx_id")
                if not tx_id:
                    return result("UNKNOWN")
            tx = transaction_status(tx_id)
            if tx.get("business_id") != aid or tx.get("tx_type") != operation:
                return result("UNKNOWN")
            if tx["validation_status"] == "VALID":
                agent = call(GATEWAY, "/agents/" + segment(aid))
                if (agent.get("agent_id") != aid or agent.get("org_id") != actor.org_id
                        or type(agent.get("price")) is not int or agent["price"] != payload["price"]
                        or (operation == "RegisterAgent" and
                            any(agent.get(k) != payload[k] for k in ("name", "capabilities")))):
                    raise Error(409, "链上登记与提交信息不一致", 5002)
            return result(tx["validation_status"], tx.get("block_number"))
        except Error as exc:
            if exc.status in (404, 503):
                return result("UNKNOWN")
            raise


def plan_result(data, task_id, plan_id, revision):
    if type(data.get("task_revision")) is not int or (
            data.get("task_id"), data.get("plan_id"), data.get("task_revision")) != (
            task_id, plan_id, revision):
        raise Error(409, "AI 返回了其他任务或版本的方案", 3001)
    parts = data.get("subtasks")
    if not isinstance(parts, list) or not all(isinstance(p, dict) for p in parts):
        raise Error(422, "规划缺少子任务列表", 3001)
    return [dict(p, description=p.get("description") or p.get("name")) for p in parts]


def query_execution(execution_id, org_id=None):
    target = ORGS[org_id] if org_id else "ORCHESTRATOR"
    result = call(target, "/executions/" + segment(execution_id))
    if result.get("execution_id") != execution_id:
        raise Error(409, "执行记录不匹配", 3001)
    return result
