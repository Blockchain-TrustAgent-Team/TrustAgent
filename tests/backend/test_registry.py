from unittest.mock import Mock

import pytest

from backend.app.core.wiring import get_catalog
from backend.app.domain.common import digest
from backend.app.services.catalog import Registry, Verification

URL = "/api/v1/agents"
REGISTRATION = {
    "name": "Series",
    "description": "时间序列",
    "price": 90,
    "capabilities": ["data_analysis"],
    "service_key": "org2-series",
}


@pytest.fixture
def registry(client, monkeypatch):
    service = get_catalog()
    service.registry = Mock(spec=Registry)
    monkeypatch.setitem(client.app.dependency_overrides, get_catalog, lambda: service)
    return service.registry


def test_registration_disabled_without_adapter(client, headers):
    assert (
        client.post(URL, json=REGISTRATION, headers=headers("provider2")).status_code
        == 503
    )


def test_registration_replays_by_lookup(client, headers, registry):
    auth = headers("provider2")
    forged = {**REGISTRATION, "org_id": "ORG-003"}
    assert client.post(URL, json=forged, headers=auth).status_code == 422
    registry.submit.side_effect = TimeoutError
    pending = client.post(URL, json=REGISTRATION, headers=auth)
    assert pending.status_code == 202
    agent = pending.json()["data"]["agent_id"]
    assert client.get(f"{URL}/{agent}", headers=auth).status_code == 404
    _, key, operation, payload = registry.submit.call_args.args
    assert operation == "RegisterAgent"
    assert payload["org_id"] == "ORG-002"
    registry.lookup.return_value = Verification(
        agent, operation, digest(payload), "VALID", "registration"
    )
    for _ in range(2):
        result = client.post(URL, json=REGISTRATION, headers=auth)
        assert result.status_code == 201
        assert result.json()["data"]["agent_id"] == agent
    registry.submit.assert_called_once()
    registry.lookup.assert_called_once()
    assert registry.lookup.call_args.args[1:] == (key, operation, payload, None)
    assert client.get(f"{URL}/{agent}", headers=auth).json()["data"]["price"] == 90
    assert (
        client.post(URL, json={**REGISTRATION, "price": 1}, headers=auth).status_code
        == 409
    )


def test_invalid_registration(client, headers, registry):
    auth = headers("provider3")
    registry.submit.side_effect = lambda actor, key, op, data: Verification(
        data["agent_id"], op, digest(data), "INVALID", "declined"
    )
    for _ in range(2):
        assert client.post(URL, json=REGISTRATION, headers=auth).status_code == 409
    registry.submit.assert_called_once()
    agent = registry.submit.call_args.args[-1]["agent_id"]
    assert client.get(f"{URL}/{agent}", headers=auth).status_code == 404
