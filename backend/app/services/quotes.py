"""04 转交的规划结果。未接单时允许没有服务方，但必须注明原因。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from backend.app.domain.common import Error, Json
from backend.app.domain.plans import MAX_POINTS, check_dependencies

Label = Annotated[str, Field(min_length=1, max_length=64, pattern=r"\S")]


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    subtask_id: Label
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    description: str = Field(min_length=1, max_length=4096, pattern=r"\S")
    capability: Label
    dependencies: list[Label] = Field(max_length=128)
    accepted: bool
    agent_id: Label | None = None
    org_id: Label | None = None
    price: int | None = Field(default=None, ge=0, le=MAX_POINTS)
    reason: str | None = Field(default=None, max_length=1024)


_proposal_list = TypeAdapter(
    Annotated[list[Proposal], Field(min_length=1, max_length=128)]
)


def proposals(subtasks: list[Json]) -> list[Json]:
    try:
        parts = [
            p.model_dump()
            for p in _proposal_list.validate_python(subtasks, strict=True)
        ]
    except ValidationError as exc:
        raise Error(422, "分工或报价字段不合规", 3001) from exc
    check_dependencies(parts)
    return parts


def check_offers(parts: list[Json], agents: dict[str, Json]) -> None:
    for part in parts:
        agent = agents.get(part["agent_id"])
        if not part["accepted"]:
            if not (part["reason"] or "").strip() or part["price"] not in (0, None):
                raise Error(422, "拒单须提供原因且不可收费", 3001)
            if part["agent_id"] is None and part["org_id"] is None:
                continue
        if not agent or agent["org_id"] != part["org_id"]:
            raise Error(422, "服务与组织不匹配", 3001)
        if part["accepted"] and (
            agent["status"] != "AVAILABLE"
            or part["capability"] not in agent["capabilities"]
            or part["price"] != agent["price"]
        ):
            raise Error(409, "能力、报价或服务状态已变化", 3002)
