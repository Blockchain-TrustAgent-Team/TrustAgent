from collections.abc import Callable
from contextlib import AbstractContextManager
from time import time
from typing import Protocol

from backend.app.domain.common import Actor, Error, Json, digest, new_id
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

    def login(self, username: str, password: str, key: str) -> Json:
        with self.uow() as u:
            user = u.accounts.credentials(username)
        if (
            not self.credentials.verify(password, user and user["password_hash"])
            or not user
        ):
            raise Error(401, "用户名或密码错误", 1001)
        # 不保存令牌或密码。通过验证后按相同签发时间重建原令牌。
        user_id = user["user_id"]
        scope = (user_id, "login", key)
        with self.uow() as u:
            session_id = new_id("SES")
            claims = u.requests.claim(
                *scope, digest({"username": username}), session_id
            )
            now = int(time())
            if claims is None:
                claims = {
                    "sub": user_id,
                    "jti": session_id,
                    "iat": now,
                    "exp": now + 3600,
                }
                u.requests.finish(*scope, claims)
            if claims["exp"] <= now:
                raise Error(401, "登录已过期，请使用新请求登录", 1001)
            return {
                "access_token": self.credentials.sign(claims),
                "token_type": "bearer",
                "expires_at": claims["exp"],
            }

    def authenticate(self, token: str) -> Actor:
        claims = self.credentials.decode(token)
        with self.uow() as u:
            user = u.accounts.active(claims["sub"], claims["jti"])
            if not user:
                raise Error(401, "账户或会话已失效", 1001)
            return Actor(**user, session_id=claims["jti"])

    def logout(self, actor: Actor, key: str) -> None:
        scope = (actor.user_id, "logout", key)
        with self.uow() as u:
            if (
                u.requests.claim(
                    *scope, digest({"session_id": actor.session_id}), actor.session_id
                )
                is None
            ):
                u.accounts.revoke(actor.user_id, actor.session_id)
                u.requests.finish(*scope, {"revoked": True})
