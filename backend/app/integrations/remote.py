"""出站请求只访问配置的服务。超时只表示未确认，写操作不自动重发。"""
import http.client
import json
import os
import re
from urllib.parse import urlsplit

from backend.app.domain.common import Error, digest, new_id
from backend.app.domain.idempotency import IDEMPOTENCY_KEY_PATTERN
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


def gateway_key(key):
    if not isinstance(key, str) or not re.fullmatch(IDEMPOTENCY_KEY_PATTERN, key):
        raise Error(422, "网关幂等键格式无效", 9002)
    return key


def _invalid_receipt(raw):
    # 05 当前以 409/4009 返回已提交的无效交易。普通业务冲突不能当作交易。
    if len(raw) <= MAX_RESPONSE:
        try:
            result = json.loads(raw, parse_constant=_invalid_number)
        except (ValueError, RecursionError):
            return None
        if isinstance(result, dict) and result.get("code") == 4009:
            data = result.get("data")
            if (isinstance(data, dict) and data.get("validation_status") == "INVALID"
                    and isinstance(data.get("business_id"), str) and data["business_id"]
                    and isinstance(data.get("tx_id"), str) and re.fullmatch(r"[a-f0-9]{64}", data["tx_id"])):
                return data
    return None


def call(service, path, *, body=None, key=None, method=None, user=None, trace=None):
    url = service_url(service)
    token = credential(user) if user else secret(service + "_TOKEN")
    rid = request_id()
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json",
               "X-Request-ID": trace or (rid if rid != "-" else new_id("REQ"))}
    data = None
    if body is not None:
        if service == GATEWAY:
            gateway_key(key)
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
        if service == GATEWAY and body is not None and response.status == 409:
            receipt = _invalid_receipt(raw)
            if receipt is not None:
                return receipt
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


def block_number(value):
    # Gateway 的区块号可能是十进制字符串，03 使用 PostgreSQL BIGINT。
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value < 2**63:
        raise Error(503, "交易区块号待核验", 5002)
    return value


def receipt_id(data, business_id):
    """仅选取待回查的交易号，不以重放成功代替原始交易有效。"""
    if data.get("business_id", business_id) != business_id:
        raise Error(409, "交易业务编号不一致", 5002)
    original = data.get("original_receipt")
    if original is None:
        return data.get("tx_id") or None
    receipt_business_id = business_id
    # 网关将存证/失败交易的查询编号适配为成果/执行编号，原合约回执仍绑定订单。
    field = {"SubmitEvidence": "artifact_id", "RecordFailure": "execution_id"}.get(data.get("tx_type"))
    refs = data.get("business_refs")
    if (field and data.get("business_reference_source") == "LOCAL_REQUEST" and isinstance(refs, dict)
            and refs.get(field) == business_id and isinstance(refs.get("order_id"), str)
            and refs["order_id"] and data.get("chaincode_business_id") == refs["order_id"]):
        receipt_business_id = refs["order_id"]
    if (not isinstance(original, dict) or original.get("business_id") != receipt_business_id
            or original.get("automatic_resubmit_allowed") is not False
            or original.get("recovery_status") != "CONFIRMED"
            or original.get("validation_status") != "VALID"
            or block_number(original.get("block_number")) is None
            or not isinstance(original.get("original_tx_id"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", original["original_tx_id"])):
        raise Error(503, "原始业务交易待核验", 5002)
    return original["original_tx_id"]


def transaction_status(tx_id, *, user=None):
    data = call(GATEWAY, "/transactions/" + segment(tx_id), user=user)
    if data.get("tx_id") != tx_id or data.get("validation_status") not in (
            "PENDING", "UNKNOWN", "INVALID", "VALID"):
        raise Error(409, "交易回查结果不符", 5002)
    return dict(data, block_number=block_number(data.get("block_number")))


def business_transaction(tx_id, business_id, operation, user):
    tx = transaction_status(tx_id, user=user)
    original_id = receipt_id(tx, business_id)
    if original_id != tx_id:
        tx = transaction_status(original_id, user=user)
        if receipt_id(tx, business_id) != original_id or tx["validation_status"] != "VALID":
            raise Error(503, "原始交易状态不一致", 5002)
    if tx.get("tx_type", operation) != operation:
        raise Error(409, "交易操作不一致", 5002)
    return tx


def verify_tx(tx_id):
    tx = transaction_status(tx_id)
    if tx.get("original_receipt") is not None:
        if not tx.get("business_id") or receipt_id(tx, tx["business_id"]) != tx_id:
            raise Error(503, "业务记录与原始交易号待核验", 5002)
    if tx["validation_status"] != "VALID":
        raise Error(409, "交易未确认有效", 5002)
    return tx


class RegistryAdapter:
    def submit(self, actor, key, operation, payload):
        register = operation == "RegisterAgent"
        retire = operation == "RetireAgent"
        path = "/agents" if register else "/agents/" + segment(payload["agent_id"]) + ("/retire" if retire else "/price")
        body = ({k: v for k, v in payload.items() if k != "org_id"} if register
                else {} if retire else {"price": payload["price"]})
        try:
            result = call(GATEWAY, path, body=body, method="POST" if register or retire else "PATCH",
                          key=key, user=actor.user_id)
            tx_id = receipt_id(result, payload["agent_id"])
        except Error as exc:
            if retire and exc.code == 5001 and exc.status in (409, 422):
                return Verification(payload["agent_id"], operation, digest(payload), "REJECTED")
            if exc.status != 503:
                raise
            return Verification(payload["agent_id"], operation, digest(payload), "UNKNOWN")
        if result.get("business_id") != payload["agent_id"]:
            raise Error(409, "登记交易与目标不符", 5002)
        return self.lookup(actor, key, operation, payload, tx_id)

    def lookup(self, actor, key, operation, payload, tx_id):
        aid = payload["agent_id"]
        def result(status, block=None):
            return Verification(aid, operation, digest(payload), status, tx_id, block)
        try:
            if not tx_id:
                # 当前价格可能源自后续调价，不能据此认领本次未知请求。
                if operation not in ("RegisterAgent", "RetireAgent"):
                    return result("UNKNOWN")
                agent = call(GATEWAY, "/agents/" + segment(aid), user=actor.user_id)
                tx_id = agent.get("retirement_tx_id" if operation == "RetireAgent" else "registration_tx_id")
                if not tx_id:
                    return result("UNKNOWN")
            tx = business_transaction(tx_id, aid, operation, actor.user_id)
            tx_id = tx["tx_id"]
            if tx.get("business_id") != aid or tx.get("tx_type") != operation:
                return result("UNKNOWN")
            if tx["validation_status"] == "VALID":
                agent = call(GATEWAY, "/agents/" + segment(aid), user=actor.user_id)
                if operation == "RetireAgent":
                    if (agent.get("agent_id") != aid or agent.get("org_id") != actor.org_id
                            or agent.get("status") != "RETIRED" or agent.get("retirement_tx_id") != tx_id):
                        raise Error(409, "链上下架结果与目标不一致", 5002)
                    return result("VALID", tx.get("block_number"))
                field = "registration_tx_id" if operation == "RegisterAgent" else "price_tx_id"
                if (agent.get(field, tx_id) != tx_id or agent.get("agent_id") != aid or agent.get("org_id") != actor.org_id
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
