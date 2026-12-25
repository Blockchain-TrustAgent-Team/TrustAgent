"""真实数据库和 HTTP 接入，链上登记回执仅在本测试中替换。"""
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from ai.org2_agents.main import create_app
from ai.org2_agents.service import Service
from ai.org2_agents.store import Store
from backend.app.core.wiring import get_catalog
from backend.app.domain.common import Actor, Error, digest, new_id
from backend.app.services.catalog import Verification
from shared import agent_bindings
from shared.llm import ModelError
from tests.backend.test_registry import registry, REGISTRATION

URL = "/api/v1/internal/agent-bindings"


def test_service_registration_duplicate_is_serialized(client, registry):
    service = client.app.dependency_overrides[get_catalog]()
    registry.submit.side_effect = lambda actor, key, op, p: Verification(p["agent_id"], op, digest(p), "UNKNOWN")
    def register():
        try:
            service.register(Actor("USR-003", "ORG-002", "PROVIDER"), new_id("KEY"), **REGISTRATION)
            return 202
        except Error as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: register(), range(2))) == [202, 409]
    registry.submit.assert_called_once()


def test_directory_requires_org_credential_and_valid_registration(client, headers, registry, monkeypatch):
    monkeypatch.setenv("ORG2_CALLER_TOKEN", "org2-secret")
    monkeypatch.setenv("ORG3_AGENTS_TOKEN", "org3-secret")
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=headers()).status_code == 403
    registry.submit.side_effect = TimeoutError
    pending = client.post("/api/v1/agents", json=REGISTRATION, headers=headers("provider2"))
    assert pending.status_code == 202
    two = {"Authorization": "Bearer org2-secret"}
    three = {"Authorization": "Bearer org3-secret"}
    assert client.get(URL, headers=two).json()["data"]["items"] == []
    # 单测种子目录没有有效链上登记记录，也不会被自动接入。
    registry.submit.side_effect = lambda a, k, op, p: Verification(p["agent_id"], op, digest(p), "VALID", new_id("TX"))
    body = dict(REGISTRATION, service_key="org3-report", capabilities=["report"])
    assert client.post("/api/v1/agents", json=body, headers=headers("provider3")).status_code == 201
    assert client.get(URL + "?org_id=ORG-003", headers=two).json()["data"]["items"] == []
    items = client.get(URL, headers=three).json()["data"]["items"]
    assert len(items) == 1 and items[0]["org_id"] == "ORG-003"


def wait_until(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError("automatic binding did not converge")


def test_registration_appears_without_restart_and_recovers_after_disconnect(client, headers, registry, monkeypatch, tmp_path):
    monkeypatch.setenv("ORG2_CALLER_TOKEN", "org2-secret")
    monkeypatch.setenv("ORG3_AGENTS_TOKEN", "org3-secret")
    monkeypatch.setenv("ORG2_CLEAN_AGENT_ID", "AGT-old-config-must-be-ignored")
    monkeypatch.setattr(agent_bindings, "REFRESH_SECONDS", 0.03)
    state = {"online": True}
    def directory(url, *, token, **kwargs):
        if not state["online"]:
            raise ModelError("offline")
        result = client.get(URL, headers={"Authorization": "Bearer " + token})
        assert result.status_code == 200
        return result.json()
    monkeypatch.setattr(agent_bindings, "json_request", directory)
    registry.submit.side_effect = lambda a, k, op, p: Verification(p["agent_id"], op, digest(p), "VALID", new_id("TX"))
    store = Store(tmp_path / "org2.sqlite3")
    service = Service(store, Mock())
    auth = {"Authorization": "Bearer org2-secret"}
    with TestClient(create_app(service, caller_token="org2-secret")) as org2:
        assert org2.get("/api/v1/agents", headers=auth).json()["data"]["items"] == []
        body = dict(REGISTRATION, service_key="org2-cleaning", capabilities=["data_cleaning"], price=100)
        response = client.post("/api/v1/agents", json=body, headers=headers("provider2"))
        assert response.status_code == 201
        aid = response.json()["data"]["agent_id"]
        path = "/api/v1/agents/" + aid
        wait_until(lambda: org2.get(path, headers=auth).status_code == 200)
        assert org2.get(path, headers=auth).json()["data"]["price"] == 100
        assert client.post("/api/v1/agents", json=body, headers=headers("provider2")).status_code == 409
        assert client.patch("/api/v1/agents/" + aid + "/price", json={"price": 120}, headers=headers("provider2")).status_code == 200
        wait_until(lambda: org2.get(path, headers=auth).json()["data"]["price"] == 120)
        state["online"] = False
        wait_until(lambda: org2.get(path, headers=auth).status_code == 503)
        state["online"] = True
        wait_until(lambda: org2.get(path, headers=auth).status_code == 200)
    restarted = Service(store, Mock())
    with TestClient(create_app(restarted, caller_token="org2-secret")) as org2:
        result = org2.get(path, headers=auth)
        assert result.status_code == 200 and result.json()["data"]["price"] == 120
