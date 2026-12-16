from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.app.core.database import get_engine
from backend.app.core.security import JwtCredentials
from backend.app.domain.common import Error
from backend.app.repositories.accounts import AccountsRepository
from backend.app.repositories.catalog import CatalogRepository
from backend.app.repositories.common import RequestRepository
from backend.app.repositories.orders import OrdersRepository
from backend.app.repositories.organizations import OrganizationsRepository
from backend.app.repositories.plans import PlansRepository
from backend.app.repositories.results import ResultsRepository
from backend.app.repositories.tasks import TasksRepository
from backend.app.services.auth import Auth
from backend.app.services.catalog import Catalog
from backend.app.services.orders import Orders
from backend.app.services.organizations import Organizations
from backend.app.services.plans import Plans
from backend.app.services.results import Results
from backend.app.services.tasks import EmptyFileBinding, FileBinding, Tasks


def get_file_binding(session: Session) -> FileBinding:
    # TODO(04): 用当前 session 构建文件绑定实现，事务由 transaction() 统一提交。
    return EmptyFileBinding()


class Unit:
    def __init__(self, session: Session):
        self.requests = RequestRepository(session)
        self.accounts = AccountsRepository(session)
        self.results = ResultsRepository(session)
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


def get_auth() -> Auth:
    return Auth(transaction, JwtCredentials())


def get_organizations() -> Organizations:
    return Organizations(transaction)


def get_catalog() -> Catalog:
    return Catalog(transaction)


def get_tasks() -> Tasks:
    return Tasks(transaction)


def get_plans() -> Plans:
    return Plans(transaction)


def get_orders() -> Orders:
    return Orders(transaction)


def get_results() -> Results:
    return Results(transaction)
