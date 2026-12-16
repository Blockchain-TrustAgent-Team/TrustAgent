from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.app.api.common import (
    Body,
    CurrentActor,
    IdempotencyKey,
    Limit,
    Page,
    Provider,
    success,
)
from backend.app.core.wiring import get_catalog
from backend.app.services.catalog import Catalog
from shared.schemas.http import Response

router = APIRouter(prefix="/agents")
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
def describe(
    agent_id: str,
    body: Introduction,
    actor: Provider,
    key: IdempotencyKey,
    request: Request,
    catalog: Directory,
) -> Response[AgentInfo]:
    return success(catalog.describe(actor, key, agent_id, body.description), request)
