from typing import Annotated, Literal

from fastapi import Depends, Request
from pydantic import BaseModel, Field, SecretStr

from backend.app.api.common import (
    Body,
    CurrentActor,
    IdempotencyKey,
    PolicyRouter,
    public,
    success,
)
from backend.app.core.wiring import get_auth
from backend.app.services.auth import Auth
from shared.schemas.http import Response

router = PolicyRouter(prefix="/auth")
UseAuth = Annotated[Auth, Depends(get_auth)]


class Login(Body):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=256)


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"]
    expires_at: int


@router.post("/login")
@public
def login(
    body: Login, key: IdempotencyKey, auth: UseAuth, request: Request
) -> Response[Token]:
    return success(
        auth.login(body.username, body.password.get_secret_value(), key), request
    )


class Profile(BaseModel):
    user_id: str
    role: str
    org_id: str


@router.get("/me")
def me(actor: CurrentActor, request: Request) -> Response[Profile]:
    return success(
        Profile(user_id=actor.user_id, org_id=actor.org_id, role=actor.role), request
    )


@router.post("/logout")
def logout(
    actor: CurrentActor, key: IdempotencyKey, auth: UseAuth, request: Request
) -> Response[None]:
    auth.logout(actor, key)
    return success(None, request)
