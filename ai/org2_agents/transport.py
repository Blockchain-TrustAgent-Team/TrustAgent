"""按文档 05 调用外部服务；只使用本服务挂载的凭证。"""

import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from ai.org2_agents.sales import MAX_BYTES, json_bytes


class Pending(Exception):
    """外部结果未决，不能作为子任务计算失败。"""


class NotSubmitted(Pending):
    """本机在发送前拒绝，可保留业务标识及原键后重试。"""


def gateway_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise NotSubmitted("网关幂等键格式无效，请修正调用方")
    return value


def segment(value):
    return quote(value, safe="")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Transport:
    def __init__(self):
        self.backend = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
        self.gateway = os.getenv("BLOCKCHAIN_GATEWAY_URL", "http://127.0.0.1:3000").rstrip("/")
        self.backend_token = os.getenv("ORG2_BACKEND_TOKEN", "")
        self.grant = ContextVar("org2_file_grant", default=None)
        self.gateway_token = os.getenv("ORG2_GATEWAY_TOKEN", "")
        self.opener = build_opener(NoRedirect())
        for base in (self.backend, self.gateway):
            parsed = urlsplit(base)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
                raise ValueError("外部服务地址配置无效")

    def call(self, service, method, path, *, body=None, key=None, content_type="application/json", binary=False):
        if service == "gateway" and method != "GET":
            gateway_key(key)
        token = (self.grant.get() or self.backend_token) if service == "backend" else self.gateway_token
        if not token:
            raise NotSubmitted("尚未配置 Org2 对应外部服务凭证")
        headers = {"Authorization": f"Bearer {token}", "X-Request-ID": str(uuid4())}
        if key:
            headers["Idempotency-Key"] = key
        if body is not None:
            headers["Content-Type"] = content_type
        base = self.backend if service == "backend" else self.gateway
        request = Request(base + "/api/v1" + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=15) as response:
                content = response.read(MAX_BYTES + 1)
                if len(content) > MAX_BYTES:
                    raise Pending("外部响应超过大小限制")
                if binary:
                    return content
                envelope = json.loads(content)
                if envelope.get("code") != 0 or not isinstance(envelope.get("data"), (dict, list)):
                    raise Pending("外部响应不符合统一协议")
                return envelope["data"]
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            # 不记录响应正文、令牌或未经清理的服务错误。
            raise Pending("外部服务暂不可用或响应无效，等待核验") from exc

    def get(self, service, path):
        return self.call(service, "GET", path)

    @contextmanager
    def file_grant(self, token):
        reset = self.grant.set(token)
        try:
            yield
        finally:
            self.grant.reset(reset)

    def post(self, service, path, value, key):
        return self.call(service, "POST", path, body=json_bytes(value), key=key)

    def download(self, file_id):
        path = "/files/" + segment(file_id)
        metadata = self.get("backend", path)
        return metadata, self.call("backend", "GET", path + "/download", binary=True)

    def upload(self, content, filename, fields, key):
        boundary = "Org2" + uuid4().hex
        parts = []
        for name, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(),
            content, f"\r\n--{boundary}--\r\n".encode(),
        ])
        return self.call("backend", "POST", "/files", body=b"".join(parts), key=key,
                         content_type=f"multipart/form-data; boundary={boundary}")
