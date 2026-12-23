"""当前登录身份的链上积分余额。"""
from fastapi import Request

from backend.app.api.common import CurrentActor, PolicyRouter, require_roles, success
from backend.app.integrations import chain

router = PolicyRouter()


@router.get("/wallet")
@require_roles("CLIENT", "PROVIDER")
def balance(request: Request, actor: CurrentActor):
    return success(chain.wallet(actor), request)
