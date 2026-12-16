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


def test_current_actor(client, headers, engine):
    from sqlalchemy import update

    from backend.app.models import User

    path = "/api/v1/auth/me"
    h = headers()
    assert client.get(path, headers=h).json()["data"] == {
        "user_id": "USR-001",
        "org_id": "ORG-001",
        "role": "CLIENT",
    }
    assert client.get(path).status_code == 401
    assert (
        client.get(
            path, headers={"Authorization": h["Authorization"] + "bad"}
        ).status_code
        == 401
    )
    with engine.begin() as db:
        db.execute(
            update(User).where(User.user_id == "USR-001").values(status="DISABLED")
        )
    assert client.get(path, headers=h).status_code == 401


def test_logout_revokes_only_current_session(client, headers, engine):
    old = headers()
    new = client.post(
        "/api/v1/auth/login",
        json={"username": "buyer1", "password": "temporary-password"},
        headers={"Idempotency-Key": "second"},
    ).json()["data"]
    assert client.post("/api/v1/auth/logout", headers=old).status_code == 200
    engine.dispose()
    assert client.get("/api/v1/auth/me", headers=old).status_code == 401
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer " + new["access_token"]},
        ).status_code
        == 200
    )
