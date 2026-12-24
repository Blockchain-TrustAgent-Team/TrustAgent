"""组织服务专用目录，组织归属仅从服务凭证确定。"""
import hmac
import os

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from backend.app.api.common import success
from backend.app.core.wiring import transaction
from backend.app.domain.common import Error
from backend.app.models import Agent, BlockchainTransaction, Organization

router = APIRouter()


def binding_org(bearer: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False))):
    if not bearer:
        raise Error(401, "需要组织服务凭证", 1001)
    configured = [(org, os.getenv(name, "")) for org, name in (
        ("ORG-002", "ORG2_CALLER_TOKEN"), ("ORG-003", "ORG3_AGENTS_TOKEN"))]
    if configured[0][1] and configured[0][1] == configured[1][1]:
        raise Error(503, "组织目录凭证必须分别配置", 9001)
    matches = [org for org, token in configured if token and hmac.compare_digest(
        bearer.credentials.encode(), token.encode())]
    if len(matches) != 1:
        raise Error(403, "无权查询组织目录", 1003)
    return matches[0]


@router.get("/internal/agent-bindings")
def bindings(request: Request, org_id: str = Depends(binding_org)):
    with transaction() as u:
        rows = u.session.scalars(select(Agent).join(Organization).join(
            BlockchainTransaction, BlockchainTransaction.tx_id == Agent.registration_tx_id
        ).where(Agent.org_id == org_id, Agent.status != "RETIRED", Organization.status == "ACTIVE",
                BlockchainTransaction.tx_type == "RegisterAgent", BlockchainTransaction.status == "VALID",
                BlockchainTransaction.business_id == Agent.agent_id).order_by(Agent.agent_id))
        items = [{k: getattr(row, k) for k in ("agent_id", "org_id", "service_key", "name",
                                               "capabilities", "price", "registration_tx_id")} for row in rows]
        return success(dict(items=items, next_cursor=None), request)
