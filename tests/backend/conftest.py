from backend.app.models import File

"""每轮测试只迁移、清理本进程新建的临时 schema。"""

from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.app.core.database import get_engine
from backend.app.main import app
from backend.app.models import Base
from database.seeds.demo import seed

PASSWORD = "temporary-password"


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
def clean(database):
    with database.begin() as db:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
    return database


@pytest.fixture(scope="session")
def accounts(database):
    seed(PASSWORD, catalog=True)
    with database.connect() as db:
        return [
            (t, [dict(r) for r in db.execute(select(t)).mappings()])
            for t in Base.metadata.sorted_tables
            if t.name in {"organizations", "users", "agents"}
        ]


@pytest.fixture
def engine(accounts, clean):
    with clean.begin() as db:
        for table, rows in accounts:
            db.execute(insert(table), rows)
        for i in (1, 2):
            db.execute(
                insert(File).values(
                    file_id=f"FIL-{i:03}",
                    owner_id="USR-001",
                    storage_key=f"sample-{i}",
                    filename=f"sales{i}.csv",
                    size_bytes=10,
                    mime_type="text/csv",
                    sha256=f"{i:064x}",
                )
            )
    return clean


@pytest.fixture
def client(engine, monkeypatch):
    monkeypatch.setenv("JWT_SECRET", uuid4().hex)
    with TestClient(app) as http:
        yield http


@pytest.fixture
def headers(client):
    tokens = {}

    def build(username="buyer1", key=None):
        if username not in tokens:
            result = client.post(
                "/api/v1/auth/login",
                json={"username": username, "password": PASSWORD},
                headers={"Idempotency-Key": uuid4().hex},
            )
            assert result.status_code == 200, result.text
            tokens[username] = result.json()["data"]["access_token"]
        return {
            "Authorization": "Bearer " + tokens[username],
            "Idempotency-Key": key or uuid4().hex,
        }

    return build
