"""仅覆盖 HTTP 权限策略，以依赖替身隔离账号与数据库。"""

from inspect import iscoroutinefunction
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.app.api.common import (
    CurrentActor,
    PolicyRouter,
    install_errors,
    require_roles,
)
from backend.app.api.router import router
from backend.app.core.wiring import get_auth, get_tasks
from backend.app.domain.common import Actor
from backend.app.services.auth import Auth
from backend.app.services.tasks import Tasks
from shared.service import create_service

BEARER = {"Authorization": "Bearer test"}
BUYER = Actor("USR-1", "ORG-001", "CLIENT")
PROVIDER = Actor("USR-2", "ORG-002", "PROVIDER")


def _app(routes, auth):
    app = create_service("backend")
    install_errors(app)
    app.include_router(routes)
    app.dependency_overrides[get_auth] = lambda: auth
    return app


def test_only_login_is_public_in_business_api():
    auth = Mock(spec=Auth)
    app = _app(router, auth)
    public = {
        (method, path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/v1/")
        for method, operation in operations.items()
        if not operation.get("security")
    }
    assert public == {("post", "/api/v1/auth/login")}
    auth.login.return_value = {
        "access_token": "test",
        "token_type": "bearer",
        "expires_at": 123,
    }
    with TestClient(app) as http:
        result = http.post(
            "/api/v1/auth/login",
            headers={"Idempotency-Key": "login"},
            json={"username": "demo", "password": "test"},
        )
        assert result.status_code == 200
        assert http.get("/api/v1/auth/me").status_code == 401
        auth.authenticate.assert_not_called()


def test_role_guard_and_actor_share_one_authentication_per_request():
    auth, tasks = Mock(spec=Auth), Mock(spec=Tasks)
    app = _app(router, auth)
    app.dependency_overrides[get_tasks] = lambda: tasks
    with TestClient(app) as http:
        auth.authenticate.return_value = PROVIDER
        denied = http.get("/api/v1/tasks", headers=BEARER)
        assert denied.status_code == 403 and denied.json()["code"] == 1003
        tasks.page.assert_not_called()
        auth.authenticate.assert_called_once_with("test")

        auth.authenticate.return_value = BUYER
        tasks.page.return_value = {"items": [], "next_cursor": None}
        assert http.get("/api/v1/tasks", headers=BEARER).status_code == 200
        tasks.page.assert_called_once_with(BUYER, None, 20)
        assert auth.authenticate.call_count == 2
        denied = http.patch(
            "/api/v1/agents/AGT-1",
            headers={**BEARER, "Idempotency-Key": "update"},
            json={"description": "demo"},
        )
        assert denied.status_code == 403


def test_policies_preserve_handlers_and_protect_routes_without_actor_parameter():
    routes = PolicyRouter()

    @routes.get("/member")
    def member():
        return "ok"

    async def detail(item_id: int, actor: CurrentActor):
        return [item_id, actor.user_id]

    mark = require_roles("SUPERVISOR", "PROVIDER")
    registered = routes.get("/detail/{item_id}")(mark(detail))
    assert registered is detail
    assert iscoroutinefunction(detail) and member() == "ok"
    auth = Mock(spec=Auth)
    auth.authenticate.return_value = PROVIDER
    with TestClient(_app(routes, auth)) as http:
        assert http.get("/member").status_code == 401
        assert http.get("/member", headers=BEARER).json() == "ok"
        assert http.get("/detail/5", headers=BEARER).json() == [5, PROVIDER.user_id]
        assert http.get("/detail/bad", headers=BEARER).status_code == 422
        auth.authenticate.return_value = BUYER
        assert http.get("/detail/5", headers=BEARER).status_code == 403


def test_role_declaration_after_registration_is_rejected():
    routes = PolicyRouter()

    @routes.get("/private")
    def private():
        return "ok"

    try:
        require_roles("CLIENT")(private)
    except ValueError as exc:
        assert "路由装饰器下方" in str(exc)
    else:
        raise AssertionError("注册后追加角色限制必须在启动时失败")
