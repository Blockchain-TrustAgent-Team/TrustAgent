import os
from functools import lru_cache

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, Session

from shared.config import load_settings

load_settings()


class Base(DeclarativeBase):
    pass


@lru_cache
def get_engine():
    url = URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "trustagent"),
        password=os.getenv("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "trustagent"),
    )
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 3})


def get_session():
    with Session(get_engine()) as session:
        yield session
