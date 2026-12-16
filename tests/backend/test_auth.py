from uuid import uuid4


def test_login(client):
    path = "/api/v1/auth/login"
    body = {"username": "buyer1", "password": "temporary-password"}
    h = {"Idempotency-Key": uuid4().hex, "X-Request-ID": "test-login"}
    first = client.post(path, json=body, headers=h)
    assert first.status_code == 200
    data = first.json()
    assert data["request_id"] == first.headers["X-Request-ID"] == "test-login"
    assert data["data"]["token_type"] == "bearer"
    assert (
        data["data"]["access_token"]
        == client.post(path, json=body, headers=h).json()["data"]["access_token"]
    )
    for change in [{"password": "incorrect"}, {"username": "missing"}]:
        assert client.post(path, json=body | change, headers=h).status_code == 401
    invalid = client.post(path, json=body | {"role": "ADMIN"}, headers=h)
    assert invalid.status_code == 422 and body["password"] not in invalid.text
    assert client.post(path, json=body).status_code == 422
