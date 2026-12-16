from typing import Annotated

from fastapi import Depends, Request
from pydantic import BaseModel

from backend.app.api.common import CurrentActor, Limit, Page, PolicyRouter, success
from backend.app.core.wiring import get_organizations
from backend.app.services.organizations import Organizations
from shared.schemas.http import Response

router = PolicyRouter(prefix="/organizations")
Directory = Annotated[Organizations, Depends(get_organizations)]


class OrganizationInfo(BaseModel):
    org_id: str
    name: str
    org_type: str
    msp_id: str
    description: str | None
    status: str


@router.get("")
def organizations(
    request: Request,
    actor: CurrentActor,
    directory: Directory,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Response[Page[OrganizationInfo]]:
    return success(directory.browse(cursor, limit), request)


@router.get("/{org_id}")
def organization(
    org_id: str, request: Request, actor: CurrentActor, directory: Directory
) -> Response[OrganizationInfo]:
    return success(directory.detail(org_id), request)
