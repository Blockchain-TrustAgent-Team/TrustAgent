"""服务凭证与用户 JWT 分开。文件授权只引用服务端可复查的业务范围。"""
import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass

from backend.app.domain.common import Error


def secret(name):
    value = os.getenv(name, "")
    if len(value) < 32 or not value.isascii() or not value.isprintable():
        raise Error(503, f"请配置 {name}", 9001)
    return value


def check_sender(token):
    if not token.isascii() or not hmac.compare_digest(token, secret("EVENT_TOKEN")):
        raise Error(403, "事件来源未获授权", 1003)


@dataclass(frozen=True)
class Grant:
    scope: str
    resource: str


def _signature(body):
    return hmac.new(secret("FILE_GRANT_SECRET").encode(), body.encode(), hashlib.sha256).hexdigest()


def issue(scope, resource):
    if scope not in {"plan", "child", "review"} or not re.fullmatch(r"[\w-]{1,64}", resource, re.ASCII):
        raise Error(422, "授权范围无效", 7003)
    body = f"file1.{scope}.{resource}.{int(time.time()) + 1800}"
    return body + "." + _signature(body)


def parse(token):
    match = re.fullmatch(r"file1\.(plan|child|review)\.([A-Za-z0-9_-]{1,64})\.([0-9]{1,12})\.([a-f0-9]{64})", token)
    if not match or not hmac.compare_digest(_signature(token.rsplit(".", 1)[0]), match[4]):
        raise Error(403, "文件授权无效", 7003)
    if int(match[3]) <= time.time():
        raise Error(403, "文件授权已过期", 7003)
    return Grant(match[1], match[2])
