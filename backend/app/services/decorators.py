"""同步业务用例的本地事务与幂等策略，不依赖 HTTP 或 ORM。"""

from collections.abc import Callable
from functools import wraps
from inspect import iscoroutinefunction, signature
from typing import Concatenate, Literal, NamedTuple, ParamSpec, TypeVar

from backend.app.domain.common import Json
from backend.app.services.ports import Requests

S = TypeVar("S")
U = TypeVar("U")
P = ParamSpec("P")
R = TypeVar("R")


class Scope(NamedTuple):
    actor_id: str
    operation: str
    key: str


def transactional(
    method: Callable[Concatenate[S, U, P], R],
) -> Callable[Concatenate[S, P], R]:
    """仅装饰单个数据库阶段。第二个参数由当前实例的 uow 注入。"""
    if iscoroutinefunction(method):
        raise TypeError("同步工作单元不能装饰异步方法")
    sig = signature(method)
    owner, internal, *public = sig.parameters.values()

    @wraps(method)
    def run(self, /, *args, **kwargs):
        with self.uow() as unit:
            return method(self, unit, *args, **kwargs)

    # 对调用方、审计和依赖注入都隐藏内部参数。
    run.__signature__ = sig.replace(parameters=[owner, *public])
    run.__annotations__ = {
        k: v for k, v in method.__annotations__.items() if k != internal.name
    }
    return run


def idempotent(
    requests: Requests,
    scope: Scope,
    fingerprint: str,
    business_id: str,
    *,
    status: Literal["COMPLETED", "PROCESSING"] = "COMPLETED",
):
    """在鉴权、加锁后装饰当前事务内的写操作，失败交给外层回滚。"""

    def decorate(write: Callable[[], Json]) -> Callable[[], Json]:
        if iscoroutinefunction(write):
            raise TypeError("同步幂等策略不能装饰异步操作")

        @wraps(write)
        def execute() -> Json:
            saved = requests.claim(*scope, fingerprint, business_id)
            if saved is not None:
                return saved
            receipt = write()
            if status == "COMPLETED":
                requests.finish(*scope, receipt)
            else:
                requests.finish(*scope, receipt, status=status)
            return receipt

        return execute

    return decorate
