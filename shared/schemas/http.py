from typing import Generic, Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Health(BaseModel):
    service: str
    status: Literal["ok"] = "ok"


class Response(BaseModel, Generic[T]):
    code: int
    message: str
    data: T
    request_id: str
