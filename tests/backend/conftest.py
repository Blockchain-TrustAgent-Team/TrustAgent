"""每轮测试只迁移、清理本进程新建的临时 schema。"""

from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.app.core.database import get_engine


@pytest.fixture(scope="session")
def database():
    admin = get_engine()
    schema = "test_" + uuid4().hex
    with admin.begin() as db:
        db.execute(CreateSchema(schema))
    try:
        with pytest.MonkeyPatch.context() as env:
            env.setenv("PGOPTIONS", "-csearch_path=" + schema)
            get_engine.cache_clear()
            engine = get_engine()
            with engine.connect() as db:
                assert (
                    db.exec_driver_sql("SELECT current_schema()").scalar_one() == schema
                )
            config = Config("alembic.ini")
            command.upgrade(config, "head")
            command.upgrade(config, "head")
            yield engine
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        with admin.begin() as db:
            db.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def engine(database):
    return database
