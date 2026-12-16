import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

Json = dict[str, Any]


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


def digest(obj: Json) -> str:
    data = json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(data.encode()).hexdigest()


class Error(Exception):
    def __init__(self, status: int, message: str, code: int = 2000):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Actor:
    user_id: str
    org_id: str
    role: str
    session_id: str = ""

    def require(self, role: str) -> None:
        if self.role != role:
            raise Error(403, "当前身份无权执行该操作", 1003)
