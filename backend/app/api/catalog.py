from typing import Annotated

from fastapi import Depends, Request
from fastapi import Response as HttpResponse
from pydantic import BaseModel, Field

from backend.app.api.common import (
    Body,
    CurrentActor,
    IdempotencyKey,
    Limit,
    Page,
    PolicyRouter,
    require_roles,
    success,
)
from backend.app.core.wiring import get_catalog
from backend.app.domain.common import Error
from backend.app.services.catalog import Catalog
from shared.schemas.http import Response

router = PolicyRouter(prefix="/agents")
Directory = Annotated[Catalog, Depends(get_catalog)]


class AgentInfo(BaseModel):
    agent_id: str
    org_id: str
    owner_msp: str
    name: str
    description: str | None
    capabilities: list[str]
    service_key: str
    price: int
    status: str


@router.get("")
def agents(
    request: Request,
    actor: CurrentActor,
    catalog: Directory,
    capability: str | None = None,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Response[Page[AgentInfo]]:
    return success(catalog.browse(capability, cursor, limit), request)


@router.get("/{agent_id}")
def agent(
    agent_id: str, request: Request, actor: CurrentActor, catalog: Directory
) -> Response[AgentInfo]:
    return success(catalog.detail(agent_id), request)


class History(BaseModel):
    agent_id: str
    completed_count: int
    success_count: int


@router.get("/{agent_id}/history")
def history(
    agent_id: str, request: Request, actor: CurrentActor, catalog: Directory
) -> Response[History]:
    return success(catalog.history(agent_id), request)


class Introduction(Body):
    description: str = Field(max_length=5000)


@router.patch("/{agent_id}")
@require_roles("PROVIDER")
def describe(
    agent_id: str,
    body: Introduction,
    actor: CurrentActor,
    key: IdempotencyKey,
    request: Request,
    catalog: Directory,
) -> Response[AgentInfo]:
    return success(catalog.describe(actor, key, agent_id, body.description), request)


class Registration(Introduction):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    capabilities: list[
        Annotated[str, Field(min_length=1, max_length=64, pattern=r"\S")]
    ] = Field(min_length=1, max_length=64)
    service_key: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    price: int = Field(strict=True, ge=0, lt=2**53)


class Change(BaseModel):
    agent_id: str
    status: str
    tx_id: str | None = None


def _receipt(change: dict, request: Request, response: HttpResponse):
    if change["status"] == "INVALID":
        raise Error(409, "服务变更交易无效", 5002)
    if change["status"] != "VALID":
        response.status_code = 202
    return success(Change.model_validate(change), request)


@router.post("", status_code=201, responses={202: {"model": Response[Change]}})
@require_roles("PROVIDER")
def register(
    body: Registration,
    actor: CurrentActor,
    key: IdempotencyKey,
    request: Request,
    response: HttpResponse,
    catalog: Directory,
) -> Response[Change]:
    change = catalog.register(actor, key, **body.model_dump())
    return _receipt(change, request, response)


class NewPrice(Body):
    price: int = Field(strict=True, ge=0, lt=2**53)


@router.patch("/{agent_id}/price", responses={202: {"model": Response[Change]}})
@require_roles("PROVIDER")
def reprice(
    agent_id: str,
    body: NewPrice,
    actor: CurrentActor,
    key: IdempotencyKey,
    request: Request,
    response: HttpResponse,
    catalog: Directory,
) -> Response[Change]:
    change = catalog.reprice(actor, key, agent_id, body.price)
    return _receipt(change, request, response)
