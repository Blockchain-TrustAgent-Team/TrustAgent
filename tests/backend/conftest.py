"""每轮测试只迁移、清理本进程新建的临时 schema。"""

import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.app.core import wiring
from backend.app.core.database import get_engine
from backend.app.core.wiring import get_orders, get_plans
from backend.app.domain.common import Error
from backend.app.main import app
from backend.app.models import Base, File
from backend.app.services.orders import Availability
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


class FixtureFileBinding:
    """仅供测试和演示，模拟 04 的文件校验、行锁和绑定。"""

    def __init__(self, session: Session):
        self.session = session

    def bind_inputs(self, task_id: str, owner_id: str, file_ids: list[str]) -> None:
        stmt = (
            select(File)
            .where(File.file_id.in_(file_ids))
            .order_by(File.file_id)
            .with_for_update()
        )
        files = self.session.scalars(stmt).all()
        if len(files) != len(file_ids):
            raise Error(404, "输入文件不存在", 7002)
        for file in files:
            if file.owner_id != owner_id:
                raise Error(403, "无权使用此文件", 7003)
            if file.task_id is not None:
                raise Error(409, "输入文件已关联任务", 7004)
            file.task_id = task_id
        self.session.flush()


@pytest.fixture
def client(engine, monkeypatch):
    monkeypatch.setattr(wiring, "get_file_binding", FixtureFileBinding)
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


@pytest.fixture
def availability(client):
    port = Mock(spec=Availability)
    port.verify.return_value = True
    orders = get_orders()
    orders.availability = port
    client.app.dependency_overrides[get_orders] = lambda: orders
    yield port
    client.app.dependency_overrides.pop(get_orders, None)


@pytest.fixture
def quoted(client, headers, availability):
    def load(name):
        return json.loads(
            Path(f"docs/examples/{name}.json").read_text(encoding="utf-8")
        )

    def build():
        task = load("create_task_request")
        task["input_files"].insert(0, {"file_id": "FIL-002"})
        task_id = client.post("/api/v1/tasks", headers=headers(), json=task).json()[
            "data"
        ]["task_id"]
        path = f"/api/v1/tasks/{task_id}"
        plan = client.post(
            path + "/plan", headers=headers(), json={"revision": 1}
        ).json()["data"]
        parts = load("plan")["subtasks"]
        for part in parts:
            part["description"] = part["name"]
        get_plans().save(task_id, plan["plan_id"], 1, parts, total_amount=900)
        current = client.get(path + "/plans", headers=headers()).json()["data"][
            "items"
        ][0]
        return task_id, {
            k: current[k] for k in ("plan_id", "plan_hash", "total_amount")
        }

    return build
