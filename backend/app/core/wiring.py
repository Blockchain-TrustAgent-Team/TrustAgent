from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.app.core.database import get_engine
from backend.app.core.security import JwtCredentials
from backend.app.domain.common import Error
from backend.app.repositories.accounts import AccountsRepository
from backend.app.repositories.common import RequestRepository
from backend.app.services.auth import Auth


class Unit:
    def __init__(self, session: Session):
        self.requests = RequestRepository(session)
        self.accounts = AccountsRepository(session)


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
