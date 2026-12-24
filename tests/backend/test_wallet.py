import pytest

from backend.app.integrations import remote


@pytest.mark.parametrize("username,wallet_id", [("buyer1", "USR-001"), ("provider2", "ORG-002")])
def test_wallet_uses_authenticated_account(client, headers, monkeypatch, username, wallet_id):
    def gateway(target, path, **kwargs):
        assert target == remote.GATEWAY and path == "/wallets/" + wallet_id
        assert kwargs["user"] == ("USR-001" if username == "buyer1" else "USR-003")
        return dict(wallet_id=wallet_id, available_balance=100, frozen_balance=0)
    monkeypatch.setattr(remote, "call", gateway)
    assert client.get("/api/v1/wallet").status_code == 401
    response = client.get("/api/v1/wallet", headers=headers(username))
    assert response.status_code == 200
    assert response.json()["data"]["wallet_id"] == wallet_id
