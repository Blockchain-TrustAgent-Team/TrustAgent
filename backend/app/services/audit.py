"""写用例审计。只记录白名单标识，不序列化参数、响应或异常。"""

import logging
import re
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from inspect import iscoroutinefunction, signature
from time import perf_counter
from typing import ParamSpec, TypeVar

from backend.app.domain.common import Actor, Error

logger = logging.getLogger("trustagent.audit")
P = ParamSpec("P")
R = TypeVar("R")
_request_id = ContextVar[Callable[[], str | None]]("request_id", default=lambda: None)
_identifier = re.compile(r"[A-Za-z0-9_-]{1,64}")
_resources = {
    "task_id": "TSK-",
    "order_id": "ORD-",
    "plan_id": "PLN-",
    "agent_id": "AGT-",
}


@contextmanager
def request_context(read_id: Callable[[], str | None]):
    token = _request_id.set(read_id)
    try:
        yield
    finally:
        _request_id.reset(token)


def safe_id(value, prefix: str = "") -> str:
    if (
        isinstance(value, str)
        and value.startswith(prefix)
        and _identifier.fullmatch(value)
    ):
        return value
    return "-"


def request_id() -> str:
    return safe_id(_request_id.get()())


def _business_ids(arguments, response) -> str:
    # 创建操作的 ID 由用例返回。内部核验操作从 VerifiedResult 读取。
    fields = response if isinstance(response, dict) else {}
    result = arguments.get("result")
    ids = []
    for name, prefix in _resources.items():
        value = fields.get(name, arguments.get(name, getattr(result, name, None)))
        identifier = safe_id(value, prefix)
        if identifier != "-":
            ids.append(f"{name}={identifier}")
    return " ".join(ids) or "resource=-"


def audit(operation: str):
    """置于同步写用例最外层，事务退出后才记录结果。"""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", operation):
        raise ValueError("无效的审计操作名")

    def decorate(fn: Callable[P, R]) -> Callable[P, R]:
        if iscoroutinefunction(fn):
            raise TypeError("当前审计装饰器只支持同步用例")
        params = signature(fn)

        @wraps(fn)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            arguments = params.bind(*args, **kwargs).arguments
            actor = arguments.get("actor")
            user = safe_id(actor.user_id) if isinstance(actor, Actor) else "-"
            started = perf_counter()
            response, outcome = None, "error"
            try:
                response = fn(*args, **kwargs)
                outcome = "ok"
                if isinstance(response, dict):
                    status = response.get("status")
                    if status in ("PENDING", "UNKNOWN", "INVALID", "VALID"):
                        outcome = status.lower()
                return response
            except Error as exc:
                if type(exc.code) is int:
                    outcome = f"error_{exc.code}"
                raise
            finally:
                logger.info(
                    "audit operation=%s request_id=%s user_id=%s %s "
                    "outcome=%s duration_ms=%.2f",
                    operation,
                    request_id(),
                    user,
                    _business_ids(arguments, response),
                    outcome,
                    (perf_counter() - started) * 1000,
                )

        return run

    return decorate
