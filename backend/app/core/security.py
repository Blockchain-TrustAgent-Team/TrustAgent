import os
import secrets
from functools import lru_cache

import jwt

from backend.app.core.passwords import hash_password, verify_password
from backend.app.domain.common import Error, Json


@lru_cache(maxsize=1)
def _dummy_hash():
    return hash_password(secrets.token_hex(32))


class JwtCredentials:
    def __init__(self):
        self.secret = os.getenv("JWT_SECRET", "")
        if len(self.secret.encode()) < 32:
            raise Error(503, "未配置至少 32 字节的 JWT_SECRET", 1002)

    def verify(self, password: str, encoded: str | None) -> bool:
        return verify_password(password, encoded or _dummy_hash())

    def sign(self, claims: Json) -> str:
        return jwt.encode(dict(sorted(claims.items())), self.secret, algorithm="HS256")
