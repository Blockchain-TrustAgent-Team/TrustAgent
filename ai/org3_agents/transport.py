"""两个组织共用无身份的传输代码，实例只读取本组织配置，不代其他角色签名。"""
import os
import re
from graphlib import TopologicalSorter
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from .data import SAFE, canonical, read_json, sha256

MAX_FILE = 16 * 1024**2
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
KINDS = {
    "data_cleaning": ("cleaned_table", "change_log"),
    "data_analysis": ("analysis",),
    "visualization": ("chart",),
    "insight": ("insight",),
    "report": ("report",),
}


class Pending(Exception):
    """等待文件授权、外部服务或链上核验，不能计作失败。"""


class Mismatch(Exception):
    """收到的原件与授权文件摘要确实不符。"""


def resource(value):
    if not isinstance(value, str) or not re.fullmatch(ID_PATTERN, value):
        raise Pending("远端资源编号无效")
    return value


def matches(record, expected):
    return isinstance(record, dict) and all(k in record and type(record[k]) is type(v) and record[k] == v
                                            for k, v in expected.items())


class Remote:
    def __init__(self, org):
        self.org = org
        self.gateway = os.getenv("BLOCKCHAIN_GATEWAY_URL", "http://127.0.0.1:3000").rstrip("/")
        self.backend = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
        for base in (self.gateway, self.backend):
            url = urlsplit(base)
            if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                    or url.query or url.fragment or url.port == 0):
                raise ValueError("请检查后端和网关服务地址")
        self.gateway_token = os.getenv(org + "_GATEWAY_TOKEN")
        self.file_token = os.getenv(org + "_BACKEND_TOKEN")
        self.client = httpx.Client(timeout=15, trust_env=False, follow_redirects=False)

    def close(self):
        self.client.close()

    def _call(self, base, token, path, *, key=None, binary=False, **kwargs):
        if not token or not token.isascii() or not token.isprintable():
            raise Pending("未获得本次操作所需的服务凭证或文件授权")
        headers = {"Authorization": "Bearer " + token, "X-Request-ID": str(uuid4()),
                   "Accept-Encoding": "identity"}
        if key:
            headers["Idempotency-Key"] = key
        try:
            url = base + "/api/v1" + path
            with self.client.stream("POST" if key else "GET", url, headers=headers, **kwargs) as response:
                raw = bytearray()
                limit = MAX_FILE if binary else 2 * 1024**2
                for chunk in response.iter_raw(chunk_size=65536):
                    if len(raw) + len(chunk) > limit:
                        raise Pending("外部服务响应超出大小限制")
                    raw.extend(chunk)
                if binary and response.status_code == 200:
                    return bytes(raw)
                if response.status_code == 409 and binary and matches(read_json(raw), {"code": 7005}):
                    raise Mismatch("后端核验原件摘要不符")
                if response.status_code not in {200, 201, 202}:
                    raise Pending(f"外部服务返回 HTTP {response.status_code}，等待核验")
                envelope = read_json(raw)
                if not matches(envelope, {"code": 0}) or not isinstance(envelope.get("data"), dict):
                    raise Pending("外部响应不符合统一协议")
                return envelope["data"]
        except (httpx.HTTPError, OSError, ValueError, RecursionError):
            raise Pending("外部请求超时、不可达或响应格式无效") from None

    def get(self, path):
        return self._call(self.gateway, self.gateway_token, path)

    def post(self, path, body, key):
        return self._call(self.gateway, self.gateway_token, path, key=key, json=body)

    def download(self, task_id, file_id, token):
        path = "/files/" + resource(file_id)
        token = token or self.file_token
        info = self._call(self.backend, token, path)
        if (not matches(info, {"task_id": task_id, "file_id": file_id})
                or not isinstance(info.get("filename"), str)
                or not isinstance(info.get("sha256"), str)):
            raise Pending("文件归属或元数据待核验")
        content = self._call(self.backend, token, path + "/download", binary=True)
        return info, content

    def upload(self, fields, filename, content, token):
        return self._call(self.backend, token or self.file_token, "/files",
                          key=fields["execution_id"] + "-upload", data=fields,
                          files={"file": (filename, content, "application/octet-stream")})

    def valid_tx(self, tx_id):
        tx = self.get("/transactions/" + resource(tx_id))
        if not matches(tx, {"tx_id": tx_id, "validation_status": "VALID"}):
            raise Pending("交易尚未确认 VALID")

    def order(self, request):
        order = self.get("/orders/" + resource(request["order_id"]))
        if not matches(order, {k: request[k] for k in ("task_id", "order_id")}):
            raise Pending("订单归属不匹配")
        fields = ("task_id", "task_revision", "plan_id", "input_hashes", "requirements_hash", "total_amount")
        item_fields = ("subtask_id", "agent_id", "org_id", "capability", "price", "dependencies")
        try:
            locked = {k: order[k] for k in fields}
            items = [{k: item[k] for k in item_fields} for item in order["items"]]
            graph = {resource(i["subtask_id"]): i["dependencies"] for i in items}
            if (not items or order["plan_hash"] != sha256(canonical({**locked, "items": items}))
                    or any(type(n) is not int or not 0 <= n <= SAFE for n in
                           [order["escrow_amount"], order["total_amount"], *(i["price"] for i in items)])
                    or order["escrow_amount"] != order["total_amount"]
                    or order["total_amount"] != sum(item["price"] for item in items)
                    or len(graph) != len(items)
                    or any(not isinstance(deps, list) or len(set(deps)) != len(deps)
                           or not set(deps) <= graph.keys() for deps in graph.values())
                    or len({i["capability"] for i in items}) != len(items)
                    or any(i["capability"] not in KINDS or
                           i["org_id"] != ("ORG-002" if i["capability"] in {"data_cleaning", "data_analysis"}
                                           else "ORG-003") for i in items)):
                raise Pending("订单锁定方案、分工或托管余额无效")
            TopologicalSorter(graph).prepare()
        except (KeyError, TypeError, ValueError):
            raise Pending("订单快照字段不完整") from None
        self.valid_tx(order.get("escrow_tx_id"))
        return order

    def evidence(self, order_id, artifact_id, version):
        if type(version) is not int or not 1 <= version <= 2**31:
            raise Pending("成果版本无效")
        record = self.get(f"/orders/{resource(order_id)}/evidence/{resource(artifact_id)}/{version}")
        if not matches(record, {"order_id": order_id, "artifact_id": artifact_id, "version": version}):
            raise Pending("成果存证业务键不符")
        self.valid_tx(record.get("tx_id"))
        return record


def commit_once(remote, store, job, *, path, body, key, business_id, lookup):
    """先持久化提交意图。已发送或结果未知时只按原交易号/业务键查询。"""
    if not job.get("submitted"):
        job["submitted"] = True
        store.save(job)
        result = remote.post(path, body, key)
        if result.get("business_id") != business_id:
            raise Pending("网关返回了不同的业务编号")
        tx_id = result.get("tx_id")
        if result.get("original_receipt") is not None:
            result = result["original_receipt"]
            if (not matches(result, {"business_id": business_id, "automatic_resubmit_allowed": False})
                    or result.get("recovery_status") not in {"CONFIRMED", "UNCONFIRMED"}):
                raise Pending("原交易回执不一致，按业务键回查")
            tx_id = result.get("original_tx_id")
        if tx_id:
            job["tx_id"] = resource(tx_id)
            store.save(job)
        if (result.get("validation_status") != "VALID" or not job.get("tx_id")
                or result.get("recovery_status", "CONFIRMED") != "CONFIRMED"):
            raise Pending("提交结果待核验")
    elif job.get("tx_id"):
        remote.valid_tx(job["tx_id"])
    else:
        record = lookup()
        if not matches(record, body) or record.get("order_id", job["request"]["order_id"]) != job["request"]["order_id"]:
            raise Pending("按业务键查到的记录与已提交参数不一致")
        job["tx_id"] = resource(record["tx_id"])
        remote.valid_tx(job["tx_id"])
    return job["tx_id"]
