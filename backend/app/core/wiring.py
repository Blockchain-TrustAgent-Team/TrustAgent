import os
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from functools import wraps
from inspect import signature
from typing import TypeVar

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.app.core.database import get_engine
from backend.app.integrations.remote import AvailabilityAdapter, RegistryAdapter
from backend.app.core.security import JwtCredentials
from backend.app.domain.common import Error
from backend.app.repositories.accounts import AccountsRepository
from backend.app.repositories.catalog import CatalogRepository
from backend.app.repositories.common import RequestRepository
from backend.app.repositories.executions import ExecutionsRepository
from backend.app.repositories.file_binding import InputBinding
from backend.app.repositories.orders import OrdersRepository
from backend.app.repositories.organizations import OrganizationsRepository
from backend.app.repositories.plans import PlansRepository
from backend.app.repositories.results import ResultsRepository
from backend.app.repositories.tasks import TasksRepository
from backend.app.services.auth import Auth
from backend.app.services.catalog import Catalog
from backend.app.services.executions import ExecutionService
from backend.app.services.orders import Orders
from backend.app.services.organizations import Organizations
from backend.app.services.plans import Plans
from backend.app.services.results import Results
from backend.app.services.tasks import FileBinding, Tasks


def get_file_binding(session: Session) -> FileBinding:
    return InputBinding(session)


class Unit:
    def __init__(self, session: Session):
        self.session = session
        self.requests = RequestRepository(session)
        self.accounts = AccountsRepository(session)
        self.results = ResultsRepository(session)
        self.executions = ExecutionsRepository(session)
        self.orders = OrdersRepository(session)
        self.plans = PlansRepository(session)
        self.tasks = TasksRepository(session)
        self.files = get_file_binding(session)
        self.catalog = CatalogRepository(session)
        self.organizations = OrganizationsRepository(session)


@contextmanager
def transaction():
    try:
        with Session(get_engine()) as session, session.begin():
            yield Unit(session)
    except IntegrityError as exc:
        raise Error(409, "数据冲突，请刷新后重试") from exc
    except OperationalError as exc:
        raise Error(503, "暂时无法访问数据库", 9001) from exc


T = TypeVar("T")
UnitFactory = Callable[[], AbstractContextManager[Unit]]


def service(build: Callable[[UnitFactory], T]) -> Callable[[], T]:
    """将构造函数绑定到工作单元工厂，向 Depends 和编排方提供无参入口。"""

    @wraps(build)
    def provide() -> T:
        return build(transaction)

    # FastAPI 仅解析公开参数，不把工作单元当作 HTTP 入参。
    public = signature(build).replace(parameters=[])
    provide.__signature__ = public
    provide.__annotations__ = {"return": public.return_annotation}
    return provide


@service
def get_auth(uow: UnitFactory) -> Auth:
    return Auth(uow, JwtCredentials())


@service
def get_organizations(uow: UnitFactory) -> Organizations:
    return Organizations(uow)


@service
def get_catalog(uow: UnitFactory) -> Catalog:
    enabled = os.getenv("GATEWAY_USER_TOKENS") not in (None, "", "{}")
    return Catalog(uow, RegistryAdapter() if enabled else None)


@service
def get_tasks(uow: UnitFactory) -> Tasks:
    return Tasks(uow)


@service
def get_plans(uow: UnitFactory) -> Plans:
    return Plans(uow)


@service
def get_orders(uow: UnitFactory) -> Orders:
    return Orders(uow, AvailabilityAdapter())


@service
def get_results(uow: UnitFactory) -> Results:
    return Results(uow)


@service
def get_executions(uow: UnitFactory) -> ExecutionService:
    return ExecutionService(uow)
