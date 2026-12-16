from collections.abc import Callable
from contextlib import AbstractContextManager
from time import time
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
from backend.app.services.audit import audit
from backend.app.services.decorators import Scope, idempotent, transactional
from backend.app.services.ports import Requests


class Accounts(Protocol):
    def revoke(self, user_id: str, session_id: str) -> None: ...
    def active(self, user_id: str, session_id: str) -> Json | None: ...
    def credentials(self, username: str) -> Json | None: ...


class AuthUnit(Protocol):
    accounts: Accounts
    requests: Requests


class Credentials(Protocol):
    def decode(self, token: str) -> Json: ...
    def verify(self, password: str, encoded: str | None) -> bool: ...
    def sign(self, claims: Json) -> str: ...


class Auth:
    def __init__(
        self,
        uow: Callable[[], AbstractContextManager[AuthUnit]],
        credentials: Credentials,
    ):
        self.uow = uow
        self.credentials = credentials

    @audit("login")
    def login(self, username: str, password: str, key: str) -> Json:
        user = self._credentials(username)
        if (
            not self.credentials.verify(password, user and user["password_hash"])
            or not user
        ):
            raise Error(401, "用户名或密码错误", 1001)
        return self._issue(user["user_id"], username, key)

    @transactional
    def _credentials(self, u: AuthUnit, username: str) -> Json | None:
        return u.accounts.credentials(username)

    @transactional
    def _issue(self, u: AuthUnit, user_id: str, username: str, key: str) -> Json:
        scope = Scope(user_id, "login", key)
        session_id = new_id("SES")

        # 仅保存签发信息。重放时重新验密、检查有效期并签名。
        @idempotent(u.requests, scope, digest({"username": username}), session_id)
        def issue_claims() -> Json:
            now = int(time())
            return {"sub": user_id, "jti": session_id, "iat": now, "exp": now + 3600}

        claims = issue_claims()
        if claims["exp"] <= int(time()):
            raise Error(401, "登录已过期，请使用新请求登录", 1001)
        return {
            "access_token": self.credentials.sign(claims),
            "token_type": "bearer",
            "expires_at": claims["exp"],
        }

    @transactional
    def authenticate(self, u: AuthUnit, token: str) -> Actor:
        claims = self.credentials.decode(token)
        user = u.accounts.active(claims["sub"], claims["jti"])
        if not user:
            raise Error(401, "账户或会话已失效", 1001)
        return Actor(**user, session_id=claims["jti"])

    @audit("logout")
    @transactional
    def logout(self, u: AuthUnit, actor: Actor, key: str) -> None:
        scope = Scope(actor.user_id, "logout", key)

        @idempotent(
            u.requests, scope, digest({"session_id": actor.session_id}), actor.session_id
        )
        def revoke() -> Json:
            u.accounts.revoke(actor.user_id, actor.session_id)
            return {"revoked": True}

        revoke()
